"""Central PII scrubbing helpers for audit and security surfaces.

These helpers are deliberately defensive: even if a legacy row contains raw
emails or IP addresses, serialized API responses never expose them.
"""

import re
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
SENSITIVE_KEYS = frozenset(
    {
        "email",
        "email_address",
        "phone",
        "phone_number",
        "ip",
        "ip_address",
        "user_agent",
        "password",
        "password_hash",
        "access_token",
        "refresh_token",
        "authorization",
        "secret",
        "secret_key",
    }
)


def looks_like_pii(value: str) -> bool:
    """True for values that must never appear in an audit/security response."""
    return bool(EMAIL_RE.search(value) or IPV4_RE.search(value))


def scrub_text(value: str) -> str:
    """Mask email addresses and IPv4 literals embedded in free text."""
    value = EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    return IPV4_RE.sub("[REDACTED_IP]", value)


def scrub_pii(value: Any, _depth: int = 0) -> Any:
    """Recursively redact PII from dict/list payloads before storage or output."""
    if _depth > 12:
        return "[REDACTED_DEPTH]"
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in SENSITIVE_KEYS:
                result[key] = "[REDACTED]"
            else:
                result[key] = scrub_pii(item, _depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [scrub_pii(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value
