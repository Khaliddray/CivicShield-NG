"""Citizen Reporting business logic and evidence file processor."""

import os
import secrets
import hashlib
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple
from fastapi import UploadFile
from sqlalchemy import select, func, desc
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.core.security import hash_ip_for_privacy, compute_audit_hash
from backend.app.core.exceptions import ValidationException, EntityNotFoundException
from backend.app.modules.reporting.models import Report, UploadedEvidence, ReportStatusHistory
from backend.app.modules.reporting.schemas import ReportCreateRequest
from backend.app.modules.verification.models import Claim
from backend.app.modules.security_audit.models import AuditLog
from backend.app.modules.security_audit.service import SecurityAuditService, serialized_ledger_write
from backend.app.common.enums import ReportStatus, PriorityLevel, MediaType, VerificationDecision, ClaimCategory


class ReportingService:
    """Manages citizen report ingestion, evidence sanitization, and lifecycle transitions."""

    @staticmethod
    def generate_reference_number(db: Session) -> str:
        """Generate a collision-resistant, human-friendly tracking code (e.g., CS-20261104-A1B2C3)."""
        date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        for _ in range(10):
            random_suffix = secrets.token_hex(3).upper()
            ref = f"CS-{date_str}-{random_suffix}"
            exists = db.execute(select(Report.id).where(Report.reference_number == ref)).first()
            if not exists:
                return ref
        raise RuntimeError("Failed to generate unique reference number after 10 attempts.")

    # Extensions are checked alongside magic bytes; a client-supplied filename
    # or content_type is never trusted as proof of file type.
    EXTENSIONS_BY_MIME = {
        "image/jpeg": {".jpg", ".jpeg"},
        "image/png": {".png"},
        "image/webp": {".webp"},
        "audio/mpeg": {".mp3"},
        "audio/wav": {".wav"},
        "audio/ogg": {".ogg", ".oga"},
        "audio/mp4": {".m4a", ".mp4"},
        "video/mp4": {".mp4", ".m4v"},
        "video/webm": {".webm"},
        "video/quicktime": {".mov"},
        "application/pdf": {".pdf"},
        "text/plain": {".txt"},
    }
    MAX_EVIDENCE_FILES = 10

    @classmethod
    def _sniff_media_type(cls, prefix: bytes, suffix: str) -> str:
        """Determine the authoritative MIME type from bytes and extension.

        Raises ValidationException for unknown, mismatched or executable content
        before a single byte is written to the evidence vault.
        """
        allowed_extensions = set().union(*cls.EXTENSIONS_BY_MIME.values())
        if suffix not in allowed_extensions:
            raise ValidationException(
                f"Unsupported evidence file extension '{suffix}'. "
                "Allowed: images, audio, video, PDF and plain text."
            )
        if not prefix:
            raise ValidationException("Evidence files must not be empty.")

        detected: Optional[str] = None
        if prefix.startswith(b"\xff\xd8\xff"):
            detected = "image/jpeg"
        elif prefix.startswith(b"\x89PNG\r\n\x1a\n"):
            detected = "image/png"
        elif prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
            detected = "image/webp"
        elif prefix.startswith(b"RIFF") and prefix[8:12] == b"WAVE":
            detected = "audio/wav"
        elif prefix.startswith(b"%PDF-"):
            detected = "application/pdf"
        elif prefix.startswith(b"OggS"):
            detected = "audio/ogg"
        elif prefix.startswith(b"ID3") or (len(prefix) > 1 and prefix[0] == 0xFF and prefix[1] & 0xE0 == 0xE0):
            detected = "audio/mpeg"
        elif prefix[4:8] == b"ftyp":
            brand = prefix[8:12]
            if brand.strip().startswith(b"M4A"):
                detected = "audio/mp4"
            elif brand.strip() == b"qt":
                detected = "video/quicktime"
            else:
                detected = "video/mp4"
        elif prefix.startswith(b"\x1aE\xdf\xa3"):
            detected = "video/webm"
        elif b"\x00" not in prefix:
            try:
                prefix.decode("utf-8")
                detected = "text/plain"
            except UnicodeDecodeError:
                detected = None

        if detected is None or suffix not in cls.EXTENSIONS_BY_MIME.get(detected, set()):
            raise ValidationException(
                f"Evidence file content does not match its declared type ({suffix}). "
                "Executables, scripts and disguised files are rejected."
            )
        configured = (
            settings.ALLOWED_IMAGE_TYPES
            + settings.ALLOWED_AUDIO_TYPES
            + settings.ALLOWED_VIDEO_TYPES
            + settings.ALLOWED_DOCUMENT_TYPES
        )
        if detected not in configured:
            raise ValidationException(f"Detected evidence type '{detected}' is not permitted.")
        return detected

    @staticmethod
    def _detect_media_type(mime_type: str) -> str:
        """Map a trusted (server-sniffed) MIME type into domain MediaType."""
        if mime_type in settings.ALLOWED_IMAGE_TYPES:
            return MediaType.IMAGE.value
        elif mime_type in settings.ALLOWED_AUDIO_TYPES:
            return MediaType.AUDIO.value
        elif mime_type in settings.ALLOWED_VIDEO_TYPES:
            return MediaType.VIDEO.value
        elif mime_type in settings.ALLOWED_DOCUMENT_TYPES:
            return MediaType.DOCUMENT.value
        else:
            raise ValidationException(
                f"Unsupported media MIME type '{mime_type}'. Supported: images, audio recordings, video, and PDF documents."
            )

    @classmethod
    @serialized_ledger_write
    def submit_report(
        cls,
        db: Session,
        report_data: ReportCreateRequest,
        files: Optional[List[UploadFile]] = None,
        user_id: Optional[str] = None,
        client_ip: Optional[str] = None,
    ) -> Report:
        """Ingest a citizen report, sanitize attached evidence, and persist initial tracking records."""
        reference_number = cls.generate_reference_number(db)
        ip_hash = hash_ip_for_privacy(client_ip)

        # Stage and validate ALL evidence before writing a report row or a final
        # file. Nothing untrusted is ever persisted or served from the vault.
        staged: List[dict] = []
        staged_paths: List[Path] = []
        try:
            if files:
                if len(files) > cls.MAX_EVIDENCE_FILES:
                    raise ValidationException(
                        f"At most {cls.MAX_EVIDENCE_FILES} evidence files may be attached to one report."
                    )
                settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                CHUNK_SIZE = 64 * 1024
                for upload in files:
                    if not upload.filename:
                        continue

                    extension = Path(upload.filename).suffix.lower() or ".bin"
                    prefix = upload.file.read(4096)
                    upload.file.seek(0)
                    mime_type = cls._sniff_media_type(prefix, extension)
                    media_type = cls._detect_media_type(mime_type)

                    fd, temp_name = tempfile.mkstemp(prefix="stage-", suffix=".part", dir=settings.UPLOAD_DIR)
                    os.close(fd)
                    temp_path = Path(temp_name)
                    staged_paths.append(temp_path)

                    hasher = hashlib.sha256()
                    file_size = 0
                    with open(temp_path, "wb") as f:
                        while True:
                            chunk = upload.file.read(CHUNK_SIZE)
                            if not chunk:
                                break
                            file_size += len(chunk)
                            if file_size > settings.MAX_UPLOAD_SIZE_BYTES:
                                raise ValidationException(
                                    f"File '{upload.filename}' exceeds the {settings.MAX_UPLOAD_SIZE_BYTES / (1024*1024):.0f}MB limit."
                                )
                            hasher.update(chunk)
                            f.write(chunk)

                    safe_filename = f"{secrets.token_hex(16)}{extension}"
                    staged.append(
                        {
                            "original_file_name": upload.filename[:255],
                            "file_name": safe_filename,
                            "file_type": media_type,
                            # Authoritative MIME from magic bytes, never client input.
                            "mime_type": mime_type,
                            "file_size_bytes": file_size,
                            "storage_path": str(settings.UPLOAD_DIR / safe_filename),
                            "sha256_hash": hasher.hexdigest(),
                            "temp_path": temp_path,
                        }
                    )

            report = Report(
                reference_number=reference_number,
                user_id=user_id,
                title=report_data.title.strip(),
                content_text=report_data.content_text.strip(),
                encounter_location=report_data.encounter_location.strip() if report_data.encounter_location else None,
                nigerian_state=report_data.nigerian_state,
                incident_date=report_data.incident_date or datetime.now(timezone.utc),
                status=ReportStatus.SUBMITTED.value,
                priority=PriorityLevel.MEDIUM.value,
                submitter_ip_hash=ip_hash,
            )
            db.add(report)
            db.flush()

            db.add(
                ReportStatusHistory(
                    report_id=report.id,
                    previous_status="NONE",
                    new_status=ReportStatus.SUBMITTED.value,
                    notes="Report initially submitted by citizen.",
                    changed_by_user_id=user_id,
                )
            )

            for item in staged:
                db.add(UploadedEvidence(report_id=report.id, **{k: v for k, v in item.items() if k != "temp_path"}))

            db.add(
                Claim(
                    report_id=report.id,
                    claim_text=report.title,
                    category=ClaimCategory.GENERAL_ELECTORAL.value,
                    ai_confidence_score=0.5,
                    ai_analysis_summary="Preliminary submission received. Pending automated claim extraction and registry matching.",
                    ai_suggested_status=VerificationDecision.UNVERIFIED.value,
                    requires_human_review=True,
                )
            )

            SecurityAuditService.record_audit(
                db=db,
                action="REPORT_SUBMITTED",
                entity_type="REPORT",
                entity_id=report.id,
                user_id=user_id,
                ip_address=client_ip,
                details={
                    "reference_number": reference_number,
                    "state": report.nigerian_state,
                    "files_count": len(staged),
                },
                commit=False,
            )

            # Promote staged files only once all validation and DB writes succeed.
            for item in staged:
                os.replace(item["temp_path"], item["storage_path"])
            db.commit()
            db.refresh(report)
            logger.info(f"New report ingested: {reference_number} (State: {report.nigerian_state})")
            return report
        except Exception:
            db.rollback()
            for path in staged_paths:
                if path.exists():
                    path.unlink()
            # Remove any promoted files if a failure occurred after promotion.
            for item in staged:
                final = Path(item["storage_path"])
                if final.exists() and final not in staged_paths:
                    final.unlink()
            raise

    @staticmethod
    def get_by_reference(db: Session, reference_number: str) -> Optional[Report]:
        """Publicly trackable query by reference code."""
        return db.execute(
            select(Report).where(Report.reference_number == reference_number.upper().strip())
        ).scalar_one_or_none()

    @staticmethod
    def get_by_id(db: Session, report_id: str) -> Optional[Report]:
        """Internal lookup by primary key."""
        return db.execute(select(Report).where(Report.id == report_id)).scalar_one_or_none()

    @staticmethod
    def list_user_reports(db: Session, user_id: str, skip: int = 0, limit: int = 20) -> List[Report]:
        """Retrieve submission history for an authenticated citizen."""
        return list(
            db.execute(
                select(Report)
                .where(Report.user_id == user_id)
                .order_by(desc(Report.created_at))
                .offset(skip)
                .limit(limit)
            ).scalars().all()
        )

    @staticmethod
    def list_reports(
        db: Session,
        nigerian_state: Optional[str] = None,
        report_status: Optional[str] = None,
        priority: Optional[str] = None,
        search_query: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> Tuple[List[Report], int]:
        """Command Centre query for analysts and verification officers with filters and pagination."""
        query = select(Report)

        if nigerian_state:
            query = query.where(Report.nigerian_state == nigerian_state.title())
        if report_status:
            query = query.where(Report.status == report_status.upper())
        if priority:
            query = query.where(Report.priority == priority.upper())
        if search_query:
            query = query.where(
                Report.title.ilike(f"%{search_query}%") | Report.content_text.ilike(f"%{search_query}%")
            )

        total_count = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()

        items = list(
            db.execute(query.order_by(desc(Report.created_at)).offset(skip).limit(limit)).scalars().all()
        )
        return items, total_count

    # Authoritative lifecycle. Statuses are an enum, not free text, and only
    # forward transitions are permitted so a client cannot fabricate a result.
    ALLOWED_STATUS_TRANSITIONS = {
        ReportStatus.SUBMITTED.value: {
            ReportStatus.ANALYZING.value,
            ReportStatus.UNDER_REVIEW.value,
            ReportStatus.DISMISSED.value,
            ReportStatus.WITHDRAWN.value,
        },
        ReportStatus.ANALYZING.value: {
            ReportStatus.UNDER_REVIEW.value,
            ReportStatus.DISMISSED.value,
            ReportStatus.WITHDRAWN.value,
        },
        ReportStatus.UNDER_REVIEW.value: {
            ReportStatus.VERIFIED.value,
            ReportStatus.RESOLVED.value,
            ReportStatus.DISMISSED.value,
            ReportStatus.WITHDRAWN.value,
        },
        ReportStatus.VERIFIED.value: {
            ReportStatus.RESOLVED.value,
            ReportStatus.UNDER_REVIEW.value,
            ReportStatus.WITHDRAWN.value,
        },
        ReportStatus.RESOLVED.value: {ReportStatus.WITHDRAWN.value},
        ReportStatus.DISMISSED.value: {ReportStatus.WITHDRAWN.value},
        ReportStatus.WITHDRAWN.value: set(),
    }

    @classmethod
    def _validate_status_transition(cls, old_status: str, new_status: str) -> None:
        valid = {status.value for status in ReportStatus}
        if new_status not in valid:
            raise ValidationException(
                f"Unknown report status '{new_status}'. Valid statuses: {sorted(valid)}."
            )
        allowed = cls.ALLOWED_STATUS_TRANSITIONS.get(old_status, set())
        if new_status != old_status and new_status not in allowed:
            raise ValidationException(
                f"Invalid report status transition {old_status} -> {new_status}. "
                f"Allowed from {old_status}: {sorted(allowed) or ['none (terminal state)']}."
            )

    @classmethod
    @serialized_ledger_write
    def update_status(
        cls,
        db: Session,
        report_id: str,
        new_status: str,
        notes: Optional[str] = None,
        changed_by_user_id: Optional[str] = None,
    ) -> Report:
        """Update report lifecycle status and record status audit transition."""
        report = db.execute(select(Report).where(Report.id == report_id)).scalar_one_or_none()
        if not report:
            raise EntityNotFoundException("Report", report_id)

        old_status = report.status
        cls._validate_status_transition(old_status, new_status)
        report.status = new_status
        report.updated_at = datetime.now(timezone.utc)

        history = ReportStatusHistory(
            report_id=report.id,
            previous_status=old_status,
            new_status=new_status,
            notes=notes,
            changed_by_user_id=changed_by_user_id,
        )
        db.add(history)

        # Audit log entry
        SecurityAuditService.record_audit(
            db=db,
            action="REPORT_STATUS_UPDATED",
            entity_type="REPORT",
            entity_id=report.id,
            user_id=changed_by_user_id,
            details={
                "previous_status": old_status,
                "new_status": new_status,
                "notes": notes,
            },
            commit=False,
        )

        db.commit()
        db.refresh(report)
        logger.info(f"Report {report.reference_number} transitioned from {old_status} to {new_status}")
        return report

    @staticmethod
    def get_evidence(db: Session, evidence_id: str) -> UploadedEvidence:
        """Retrieve evidence item by ID or raise EntityNotFoundException."""
        evidence = db.execute(select(UploadedEvidence).where(UploadedEvidence.id == evidence_id)).scalar_one_or_none()
        if not evidence:
            raise EntityNotFoundException("UploadedEvidence", evidence_id)
        return evidence

    @staticmethod
    def get_secure_file_path(evidence: UploadedEvidence) -> Path:
        """Resolve file path securely, preventing path traversal attacks."""
        resolved = Path(evidence.storage_path).resolve()
        upload_root = settings.UPLOAD_DIR.resolve()

        # Strict containment check preventing directory traversal
        if not resolved.is_relative_to(upload_root):
            raise ValidationException("Illegal file path access attempt detected. Security violation recorded.")

        if not resolved.exists() or not resolved.is_file():
            raise EntityNotFoundException("EvidenceFile", evidence.id)

        return resolved

    @staticmethod
    def assign_analyst(
        db: Session,
        report_id: str,
        analyst_id: str,
        assigned_by_user_id: str,
        notes: Optional[str] = None,
    ) -> Report:
        """Assign an institutional analyst to an incoming report."""
        report = db.execute(select(Report).where(Report.id == report_id)).scalar_one_or_none()
        if not report:
            raise EntityNotFoundException("Report", report_id)

        report.assigned_analyst_id = analyst_id
        report.updated_at = datetime.now(timezone.utc)

        history = ReportStatusHistory(
            report_id=report.id,
            previous_status=report.status,
            new_status=report.status,
            notes=f"Assigned to analyst {analyst_id[:8]}... Notes: {notes or 'No notes provided'}",
            changed_by_user_id=assigned_by_user_id,
        )
        db.add(history)

        SecurityAuditService.record_audit(
            db=db,
            action="REPORT_ANALYST_ASSIGNED",
            entity_type="REPORT",
            entity_id=report.id,
            user_id=assigned_by_user_id,
            details={"assigned_analyst_id": analyst_id, "notes": notes},
            commit=True,
        )
        db.refresh(report)
        logger.info(f"Report {report.reference_number} assigned to analyst {analyst_id}")
        return report

    @staticmethod
    def withdraw_report(
        db: Session,
        report_id: str,
        withdrawn_by_user_id: Optional[str],
        reason: str,
    ) -> Report:
        """Withdraw a report from active investigation."""
        report = db.execute(select(Report).where(Report.id == report_id)).scalar_one_or_none()
        if not report:
            raise EntityNotFoundException("Report", report_id)

        old_status = report.status
        report.status = ReportStatus.WITHDRAWN.value
        report.updated_at = datetime.now(timezone.utc)

        history = ReportStatusHistory(
            report_id=report.id,
            previous_status=old_status,
            new_status="WITHDRAWN",
            notes=f"Report withdrawn: {reason}",
            changed_by_user_id=withdrawn_by_user_id,
        )
        db.add(history)

        SecurityAuditService.record_audit(
            db=db,
            action="REPORT_WITHDRAWN",
            entity_type="REPORT",
            entity_id=report.id,
            user_id=withdrawn_by_user_id,
            details={"reason": reason, "previous_status": old_status},
            commit=True,
        )
        db.refresh(report)
        logger.info(f"Report {report.reference_number} marked WITHDRAWN: {reason}")
        return report
