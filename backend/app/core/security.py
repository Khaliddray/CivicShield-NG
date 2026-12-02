"""Cryptographic security utilities: Argon2id password hashing, JWT lifecycle, and integrity hashing."""

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError

from backend.app.core.config import settings
from backend.app.core.exceptions import AuthenticationException

# Initialize Argon2id password hasher with configured parameters
_hasher = PasswordHasher(
    time_cost=settings.ARGON2_TIME_COST,
    memory_cost=settings.ARGON2_MEMORY_COST,
    parallelism=settings.ARGON2_PARALLELISM,
    hash_len=32,
    salt_len=16,
)


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, VerificationError):
        return False


def create_access_token(subject: str, additional_claims: Optional[Dict[str, Any]] = None, expires_delta: Optional[timedelta] = None) -> str:
    """Generate a signed, short-lived JWT access token."""
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    payload = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "type": "access",
        "jti": secrets.token_hex(16),
    }
    if additional_claims:
        payload.update(additional_claims)

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(subject: str, expires_delta: Optional[timedelta] = None) -> str:
    """Generate a signed, longer-lived JWT refresh token."""
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    payload = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "type": "refresh",
        "jti": secrets.token_hex(16),
    }

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str, expected_type: str = "access") -> Dict[str, Any]:
    """Decode and validate a JWT token."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "sub", "iat"]},
            # Tolerate small clock skew between issuer and verifier (e.g. WSL
            # hosts with drifting clocks) without weakening signature checks.
            leeway=5,
        )
        token_type = payload.get("type")
        if token_type != expected_type:
            raise AuthenticationException(f"Invalid token type. Expected '{expected_type}', got '{token_type}'.")
        return payload
    except jwt.ExpiredSignatureError:
        raise AuthenticationException("Authentication token has expired.")
    except jwt.InvalidTokenError as exc:
        raise AuthenticationException(f"Invalid authentication token: {str(exc)}")


def get_ip_hash_salt() -> str:
    """Return the dedicated IP salt.

    Deployments must set `IP_HASH_SALT` explicitly. The domain-separated
    fallback preserves compatibility with existing installations until
    production configuration validation is enabled (Phase 3).
    """
    if settings.IP_HASH_SALT:
        return settings.IP_HASH_SALT
    return f"civicshield-ip-salt-v1:{settings.SECRET_KEY}"


def hash_ip_for_privacy(ip_address: Optional[str]) -> Optional[str]:
    """Hash an IP address with a dedicated server-side salt (never a JWT key)."""
    if not ip_address:
        return None
    salted = f"{get_ip_hash_salt()}:{ip_address}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()


def hash_identifier_for_privacy(value: Optional[str]) -> Optional[str]:
    """Pseudonymise an email/user identifier before persisting it for incident response.

    The result is a stable, non-reversible correlation key: enough to link repeat
    offenders without exposing a citizen's email address in a security surface.
    """
    if not value:
        return None
    salted = f"{get_ip_hash_salt()}:identifier:{value.strip().lower()}"
    return "ident-" + hashlib.sha256(salted.encode("utf-8")).hexdigest()[:32]


def compute_audit_hash(previous_hash: str, action: str, entity_id: str, timestamp_str: str) -> str:
    """Legacy v1 ledger hash. Retained only to verify pre-v2 ledger entries."""
    entry_payload = f"{previous_hash}|{action}|{entity_id}|{timestamp_str}"
    return hashlib.sha256(entry_payload.encode("utf-8")).hexdigest()


def compute_audit_hash_v2(
    previous_hash: str,
    *,
    action: str,
    entity_type: str,
    entity_id: str,
    user_id: Optional[str],
    ip_address: Optional[str],
    user_agent: Optional[str],
    details: Optional[dict],
    recorded_at: str,
) -> str:
    """Compute a v2 ledger hash covering the complete canonical entry payload.

    v1 hashed only (previous_hash, action, entity_id, timestamp), which allowed
    silent modification of `details`, actor identity and source metadata. v2
    commits to every persisted field using a deterministic JSON encoding.
    """
    payload = {
        "v": 2,
        "previous_hash": previous_hash,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "user_id": user_id,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "details": details or {},
        "recorded_at": recorded_at,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_REVOKED_TOKENS_MEM_CACHE: set = set()


def get_token_identifier(token: str, payload: Optional[Dict[str, Any]] = None) -> str:
    """Extract jti claim or deterministic sha256 token fingerprint."""
    if payload and "jti" in payload:
        return str(payload["jti"])
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
        if "jti" in unverified:
            return str(unverified["jti"])
    except Exception:
        pass
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def revoke_token(
    db: Any,
    token: str,
    user_id: Optional[str] = None,
    reason: str = "USER_LOGOUT",
) -> None:
    """Revoke an active JWT token and add it to the cryptographic blacklist."""
    from backend.app.modules.auth.models import RevokedToken
    from sqlalchemy import select

    token_id = get_token_identifier(token)
    _REVOKED_TOKENS_MEM_CACHE.add(token_id)

    # Determine expiry
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
        if "exp" in unverified:
            expires_at = datetime.fromtimestamp(unverified["exp"], tz=timezone.utc)
    except Exception:
        pass

    existing = db.execute(select(RevokedToken).where(RevokedToken.token_identifier == token_id)).scalar_one_or_none()
    if not existing:
        revocation = RevokedToken(
            token_identifier=token_id,
            user_id=user_id,
            revoked_at=now,
            expires_at=expires_at,
            reason=reason,
        )
        db.add(revocation)
        try:
            db.commit()
        except Exception:
            db.rollback()


def is_token_revoked(db: Any, token: str) -> bool:
    """Check if token identifier exists in memory cache or persisted revoked_tokens table."""
    from backend.app.modules.auth.models import RevokedToken
    from sqlalchemy import select

    token_id = get_token_identifier(token)
    if token_id in _REVOKED_TOKENS_MEM_CACHE:
        return True

    existing = db.execute(select(RevokedToken).where(RevokedToken.token_identifier == token_id)).scalar_one_or_none()
    if existing:
        _REVOKED_TOKENS_MEM_CACHE.add(token_id)
        return True

    return False
