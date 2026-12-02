"""Database Security, Audit Ledger Verification, and Threat Monitoring Service."""

from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import List, Optional, Tuple
import threading
from sqlalchemy import select, func, desc, and_
from sqlalchemy.orm import Session, aliased

from backend.app.core.logging import logger
from backend.app.core.database import engine
from backend.app.core.security import compute_audit_hash, compute_audit_hash_v2, hash_ip_for_privacy
from backend.app.core.privacy import scrub_pii, scrub_text
from backend.app.core.exceptions import EntityNotFoundException, ValidationException
from backend.app.modules.security_audit.models import AuditLog, SecurityEvent
from backend.app.modules.security_audit.schemas import (
    AuditLedgerVerificationResult,
    SecurityMetricsOut,
)
from backend.app.modules.auth.models import User
from backend.app.common.enums import SecurityEventType

GENESIS_HASH = "GENESIS_ROOT_00000000000000000000000000000000000000000000000000000000"


def serialized_ledger_write(func):
    """Hold the audit-chain lock for a whole service transaction.

    `record_audit(commit=False)` deliberately leaves the row uncommitted so the
    caller can commit it atomically with its business record. Releasing the
    lock at that point would let a second request thread read the same
    previous hash and create a divergent chain. Wrapping the caller keeps the
    lock held until the transaction commits. The lock is reentrant so nested
    audited service calls on the same thread remain safe.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        with SecurityAuditService._audit_lock:
            return func(*args, **kwargs)

    return wrapper


class SecurityAuditService:
    """Manages immutable audit log recording, cryptographic chain verification, and security incident resolution."""

    _audit_lock = threading.RLock()

    @classmethod
    def _current_head_hash(cls, db: Session) -> str:
        """Return the true chain head visible for this write.

        Sessions are configured with ``autoflush=False`` and may hold a read
        snapshot opened before another request committed. Querying the head
        through the caller's session can therefore return a stale hash and
        create a fork. Read the committed head through a fresh connection
        while the chain lock is held; prefer any audit rows still pending in
        the caller's own transaction so nested audited calls chain correctly.
        """
        pending = [
            obj for obj in list(db.new) + list(db.dirty)
            if isinstance(obj, AuditLog) and obj.sha256_entry_hash
        ]
        if pending:
            pending_hashes = {e.sha256_entry_hash for e in pending}
            roots = [e for e in pending if e.previous_entry_hash not in pending_hashes]
            if len(roots) != 1:
                raise ValidationException("Audit ledger fork detected in the current transaction.")
            by_parent = {e.previous_entry_hash: e for e in pending}
            head = roots[0]
            while head.sha256_entry_hash in by_parent:
                head = by_parent[head.sha256_entry_hash]
            return head.sha256_entry_hash

        # Find the hash with no child, i.e. the real chain tip. This is
        # independent of recorded_at, which is not monotonic if the host clock
        # is adjusted backwards.
        child = aliased(AuditLog)
        with engine.connect() as connection:
            tips = connection.execute(
                select(AuditLog.sha256_entry_hash).where(
                    ~select(child.id).where(
                        child.previous_entry_hash == AuditLog.sha256_entry_hash
                    ).exists()
                )
            ).scalars().all()
        if len(tips) > 1:
            raise ValidationException("Audit ledger fork detected; refusing to append to an ambiguous chain.")
        return tips[0] if tips else GENESIS_HASH

    @classmethod
    def record_audit(
        cls,
        db: Session,
        action: str,
        entity_type: str,
        entity_id: str,
        user_id: Optional[str] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        details: Optional[dict] = None,
        commit: bool = True,
    ) -> AuditLog:
        """Create a new tamper-evident audit log entry chained to the previous entry hash."""
        with cls._audit_lock:
            # Establish the cryptographic link against the real committed head.
            previous_hash = cls._current_head_hash(db)

            now = datetime.now(timezone.utc)
            timestamp_str = now.isoformat()
            authority = user_id
            # Audit entries never persist raw client IPs or PII in details;
            # store the salted hash and scrub every nested payload field.
            source_ip = hash_ip_for_privacy(ip_address)
            safe_details = scrub_pii(details or {})
            safe_user_agent = scrub_text(user_agent)[:255] if user_agent else None
            current_hash = compute_audit_hash_v2(
                previous_hash,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                user_id=authority,
                ip_address=source_ip,
                user_agent=safe_user_agent,
                details=safe_details,
                recorded_at=timestamp_str,
            )

            log_entry = AuditLog(
                user_id=user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                ip_address=source_ip,
                user_agent=safe_user_agent,
                details=safe_details,
                sha256_entry_hash=current_hash,
                previous_entry_hash=previous_hash,
                recorded_at=now,
            )
            db.add(log_entry)
            if commit:
                db.commit()
                db.refresh(log_entry)
            return log_entry

    @classmethod
    def verify_ledger_integrity(cls, db: Session) -> AuditLedgerVerificationResult:
        """
        Verify the *complete* audit chain from genesis.

        No limit is applied: a truncated verification could hide tampering in
        older records. Every entry is checked against its full canonical
        payload (v2). Legacy v1 entries are accepted under their original
        narrow scheme and counted separately so the limitation is explicit.
        """
        # Order by hash linkage, never by wall-clock timestamps: system clocks
        # can move backwards (especially in containers), which would otherwise
        # make a perfectly valid chain look broken.
        entries = list(db.execute(select(AuditLog)).scalars().all())

        if not entries:
            return AuditLedgerVerificationResult(
                is_valid=True,
                total_entries_verified=0,
                verification_message="Audit ledger is empty. Chain is intact.",
            )

        def failure(entry_id: str, index: int, message: str, legacy: int = 0) -> AuditLedgerVerificationResult:
            logger.error(f"Audit ledger verification failed at {entry_id}: {message}")
            cls._log_tamper_incident(db, entry_id, message)
            return AuditLedgerVerificationResult(
                is_valid=False,
                total_entries_verified=index,
                broken_chain_at_id=entry_id,
                verification_message=f"Tampering detected at entry ID {entry_id}! {message}",
                legacy_entries_verified=legacy,
            )

        children: dict = {}
        for entry in entries:
            children.setdefault(entry.previous_entry_hash, []).append(entry)

        genesis_children = children.get(GENESIS_HASH, [])
        if not genesis_children:
            return failure(entries[0].id, 0, "Ledger does not start at the genesis hash.")
        if len(genesis_children) > 1:
            return failure(genesis_children[1].id, 0, "Audit ledger fork detected at genesis.")

        ordered: list = []
        seen: set = set()
        current = genesis_children[0]
        while current is not None:
            if current.id in seen:
                return failure(current.id, len(ordered), "Audit ledger contains a cycle.")
            seen.add(current.id)
            ordered.append(current)

            next_entries = children.get(current.sha256_entry_hash, [])
            if len(next_entries) > 1:
                return failure(next_entries[1].id, len(ordered), "Audit ledger fork detected.")
            current = next_entries[0] if next_entries else None

        if len(ordered) != len(entries):
            orphan = next(e for e in entries if e.id not in seen)
            return failure(orphan.id, len(ordered), "Orphaned audit entry is not linked to the genesis chain.")

        legacy_entries = 0
        for i, entry in enumerate(ordered):
            rec_dt = entry.recorded_at
            if rec_dt.tzinfo is None:
                rec_dt = rec_dt.replace(tzinfo=timezone.utc)
            timestamp_str = rec_dt.isoformat()

            recomputed_v2 = compute_audit_hash_v2(
                entry.previous_entry_hash,
                action=entry.action,
                entity_type=entry.entity_type,
                entity_id=entry.entity_id,
                user_id=entry.user_id,
                ip_address=entry.ip_address,
                user_agent=entry.user_agent,
                details=entry.details or {},
                recorded_at=timestamp_str,
            )
            matches = entry.sha256_entry_hash == recomputed_v2
            if not matches:
                # Pre-v2 entries only committed to four fields. Accept them
                # under the legacy scheme so historical ledgers remain valid.
                recomputed_v1 = compute_audit_hash(
                    entry.previous_entry_hash, entry.action, entry.entity_id, timestamp_str
                )
                if entry.sha256_entry_hash == recomputed_v1:
                    matches = True
                    legacy_entries += 1

            if not matches:
                return failure(
                    entry.id,
                    i,
                    "Stored entry hash does not match recomputed payload hash.",
                    legacy_entries,
                )

        message = (
            f"Cryptographic audit ledger verified successfully across {len(ordered)} entries. "
            "Hash chain is unbroken from genesis."
        )
        if legacy_entries:
            message += (
                f" Note: {legacy_entries} legacy v1 entries were verified under the "
                "original narrow hash scheme and cannot detect non-core field edits."
            )

        return AuditLedgerVerificationResult(
            is_valid=True,
            total_entries_verified=len(ordered),
            first_verified_hash=ordered[0].sha256_entry_hash,
            latest_verified_hash=ordered[-1].sha256_entry_hash,
            verification_message=message,
            legacy_entries_verified=legacy_entries,
        )

    @classmethod
    def _log_tamper_incident(cls, db: Session, entry_id: str, detail: str) -> None:
        """Create a high-severity security event when ledger tampering is identified."""
        event = SecurityEvent(
            event_type=SecurityEventType.TAMPER_DETECTED.value,
            severity="CRITICAL",
            details={"entry_id": entry_id, "detail": detail},
        )
        db.add(event)
        db.commit()

    @staticmethod
    def list_audit_logs(
        db: Session,
        action: Optional[str] = None,
        entity_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> Tuple[List[AuditLog], int]:
        """Query audit log entries with filters and pagination."""
        query = select(AuditLog)
        if action:
            query = query.where(AuditLog.action == action.upper())
        if entity_type:
            query = query.where(AuditLog.entity_type == entity_type.upper())

        total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        items = list(
            db.execute(query.order_by(desc(AuditLog.recorded_at)).offset(skip).limit(limit)).scalars().all()
        )
        return items, total

    @staticmethod
    def list_security_events(
        db: Session,
        resolved: Optional[bool] = None,
        event_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> Tuple[List[SecurityEvent], int]:
        """Query technical security events."""
        query = select(SecurityEvent)
        if resolved is not None:
            query = query.where(SecurityEvent.resolved == resolved)
        if event_type:
            query = query.where(SecurityEvent.event_type == event_type.upper())

        total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        items = list(
            db.execute(query.order_by(desc(SecurityEvent.created_at)).offset(skip).limit(limit)).scalars().all()
        )
        return items, total

    @staticmethod
    def resolve_event(
        db: Session,
        event_id: str,
        resolution_notes: str,
        officer_user_id: str,
    ) -> SecurityEvent:
        """Mark an open security incident as resolved with officer notes."""
        event = db.execute(select(SecurityEvent).where(SecurityEvent.id == event_id)).scalar_one_or_none()
        if not event:
            raise EntityNotFoundException("SecurityEvent", event_id)

        event.resolved = True
        event.resolved_at = datetime.now(timezone.utc)
        event.resolution_notes = resolution_notes.strip()
        db.commit()
        db.refresh(event)
        logger.info(f"Security event {event_id} marked resolved by officer {officer_user_id}")
        return event

    @staticmethod
    def get_metrics(db: Session) -> SecurityMetricsOut:
        """Aggregate security KPIs across the platform."""
        now = datetime.now(timezone.utc)
        yesterday = now - timedelta(hours=24)

        # Failed logins in last 24h
        failed_logins = db.execute(
            select(func.count())
            .select_from(SecurityEvent)
            .where(
                and_(
                    SecurityEvent.event_type == SecurityEventType.AUTH_FAILURE.value,
                    SecurityEvent.created_at >= yesterday,
                )
            )
        ).scalar_one()

        # Currently locked accounts
        locked_accounts = db.execute(
            select(func.count()).select_from(User).where(User.locked_until > now)
        ).scalar_one()

        # Unresolved security events
        unresolved_events = db.execute(
            select(func.count()).select_from(SecurityEvent).where(SecurityEvent.resolved == False)
        ).scalar_one()

        # Tamper incidents
        tamper_incidents = db.execute(
            select(func.count())
            .select_from(SecurityEvent)
            .where(SecurityEvent.event_type == SecurityEventType.TAMPER_DETECTED.value)
        ).scalar_one()

        # Total audit records
        total_audits = db.execute(select(func.count()).select_from(AuditLog)).scalar_one()

        return SecurityMetricsOut(
            failed_logins_last_24h=failed_logins,
            currently_locked_accounts=locked_accounts,
            unresolved_security_events=unresolved_events,
            tamper_incidents_detected=tamper_incidents,
            total_audit_records_logged=total_audits,
            ledger_integrity_status="TAMPER_DETECTED" if tamper_incidents > 0 else "VERIFIED_SECURE",
        )
