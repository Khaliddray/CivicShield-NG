"""Pydantic schemas for Database Security, Tamper-Evident Auditing, and Incident Response."""

from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field, field_validator
from backend.app.core.privacy import scrub_pii, scrub_text, looks_like_pii
from backend.app.core.security import hash_identifier_for_privacy


class AuditLogOut(BaseModel):
    """Immutable audit record entry."""

    id: str
    user_id: Optional[str] = None
    action: str
    entity_type: str
    entity_id: str
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    details: Optional[dict] = {}
    sha256_entry_hash: str
    previous_entry_hash: str
    recorded_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("ip_address", mode="before")
    @classmethod
    def hide_raw_ip(cls, value: Optional[str]) -> Optional[str]:
        """Legacy rows may hold raw IPs; never publish them."""
        if value and looks_like_pii(value):
            return "[REDACTED_IP]"
        return value

    @field_validator("user_agent", mode="before")
    @classmethod
    def clean_user_agent(cls, value: Optional[str]) -> Optional[str]:
        return scrub_text(value) if value else value

    @field_validator("details", mode="before")
    @classmethod
    def clean_details(cls, value: Optional[dict]) -> dict:
        return scrub_pii(value or {})


class AuditLedgerVerificationResult(BaseModel):
    """Cryptographic ledger verification report."""

    is_valid: bool
    total_entries_verified: int
    first_verified_hash: Optional[str] = None
    latest_verified_hash: Optional[str] = None
    broken_chain_at_id: Optional[str] = None
    verification_message: str
    legacy_entries_verified: int = 0


class SecurityEventOut(BaseModel):
    """Security incident monitor record."""

    id: str
    event_type: str
    severity: str
    ip_address: Optional[str] = None
    user_identifier: Optional[str] = None
    details: Optional[dict] = {}
    resolved: bool
    resolved_at: Optional[datetime] = None
    resolution_notes: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("ip_address", mode="before")
    @classmethod
    def hide_raw_ip(cls, value: Optional[str]) -> Optional[str]:
        if value and looks_like_pii(value):
            return "[REDACTED_IP]"
        return value

    @field_validator("user_identifier", mode="before")
    @classmethod
    def pseudonymise_identifier(cls, value: Optional[str]) -> Optional[str]:
        # Legacy rows may contain an email address; publish only a stable hash.
        if value and not str(value).startswith("ident-"):
            return hash_identifier_for_privacy(value)
        return value

    @field_validator("details", mode="before")
    @classmethod
    def clean_details(cls, value: Optional[dict]) -> dict:
        return scrub_pii(value or {})

    @field_validator("resolution_notes", mode="before")
    @classmethod
    def clean_resolution_notes(cls, value: Optional[str]) -> Optional[str]:
        return scrub_text(value) if value else value


class SecurityEventResolveRequest(BaseModel):
    """Payload to resolve an open security incident."""

    resolution_notes: str = Field(min_length=10, description="Mandatory notes on how the security incident was investigated and resolved")


class SecurityMetricsOut(BaseModel):
    """High-level security overview KPIs for the Command Centre."""

    failed_logins_last_24h: int
    currently_locked_accounts: int
    unresolved_security_events: int
    tamper_incidents_detected: int
    total_audit_records_logged: int
    ledger_integrity_status: str  # "VERIFIED_SECURE" or "TAMPER_DETECTED"
