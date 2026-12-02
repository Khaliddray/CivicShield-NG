"""Application configuration using Pydantic Settings."""

import secrets
from typing import List, Optional
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


class Settings(BaseSettings):
    """CivicShield NG Application Settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Project Metadata
    PROJECT_NAME: str = "CivicShield NG"
    PROJECT_DESCRIPTION: str = (
        "AI-powered Electoral Information Integrity and Threat Intelligence Platform"
    )
    PROJECT_VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"  # development, testing, staging, production
    DEBUG: bool = False

    # Security & JWT Tokens
    SECRET_KEY: str = Field(
        default="",
        description=(
            "Cryptographic secret key for signing JWT tokens. Required in production; "
            "an ephemeral key is generated per process for local development."
        ),
    )
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60  # 1 hour
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7  # 7 days

    # Separate salt for deterministic one-way IP hashing. This MUST NOT be the
    # JWT signing key: rotating signing keys must not invalidate privacy hashes.
    IP_HASH_SALT: str = Field(
        default="",
        description="Server-side salt for salted SHA-256 citizen IP hashing (independent of SECRET_KEY)",
    )

    # Password Policy (Argon2id)
    ARGON2_TIME_COST: int = 3
    ARGON2_MEMORY_COST: int = 65536  # 64 MB
    ARGON2_PARALLELISM: int = 4

    # Database Configuration
    DATABASE_URL: str = Field(
        default="sqlite:///./civicshield.db",
        description="Database connection URL (PostgreSQL in production, SQLite locally)",
    )
    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10

    # Cross-Origin Resource Sharing (CORS)
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

    # File Upload & Media Storage
    UPLOAD_DIR: Path = Path("./uploads")
    MAX_UPLOAD_SIZE_BYTES: int = 25 * 1024 * 1024  # 25 MB max file size
    ALLOWED_IMAGE_TYPES: List[str] = ["image/jpeg", "image/png", "image/webp"]
    ALLOWED_AUDIO_TYPES: List[str] = ["audio/mpeg", "audio/wav", "audio/ogg", "audio/mp4"]
    ALLOWED_VIDEO_TYPES: List[str] = ["video/mp4", "video/webm", "video/quicktime"]
    ALLOWED_DOCUMENT_TYPES: List[str] = ["application/pdf", "text/plain"]

    # AI Intelligence Engine
    AI_PROVIDER_TYPE: str = "local"  # "local", "gemini", "openai"
    GEMINI_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    AI_SIMILARITY_THRESHOLD: float = 0.70

    # Voice / speech. There is intentionally no credentialed STT or TTS
    # provider wired in this deployment. `local_demo` returns a clearly
    # labelled sample transcript and never claims audio was analysed.
    # Read-aloud is performed by the browser, not by this server.
    VOICE_STT_PROVIDER: str = "local_demo"  # "local_demo" | "disabled"
    VOICE_TTS_PROVIDER: str = "browser"  # "browser" | "disabled"
    SPEECH_API_KEY: Optional[str] = None

    # Early Warning & Rate Limiting
    ALERT_DUPLICATION_WINDOW_HOURS: int = 4
    RATE_LIMIT_LOGIN_ATTEMPTS: int = 5
    RATE_LIMIT_LOCKOUT_MINUTES: int = 15
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN_PER_MINUTE: int = 10
    RATE_LIMIT_REGISTER_PER_MINUTE: int = 5
    RATE_LIMIT_REPORTS_PER_MINUTE: int = 20
    RATE_LIMIT_VOICE_PER_MINUTE: int = 20
    # Only enable behind a reverse proxy that *overwrites* X-Forwarded-For.
    # Otherwise a client can spoof this header and evade every rate limit.
    TRUST_PROXY_HEADERS: bool = False

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: object) -> List[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",")]
        elif isinstance(v, (list, str)):
            return v  # type: ignore[return-value]
        raise ValueError(v)

    @model_validator(mode="after")
    def enforce_deployment_secrets(self) -> "Settings":
        """Fail closed in production; generate a development-only ephemeral key."""
        is_hardened_env = self.ENVIRONMENT.lower() in {"production", "staging"}
        if is_hardened_env:
            if len(self.SECRET_KEY) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to at least 32 characters in production/staging."
                )
            if len(self.IP_HASH_SALT) < 16:
                raise ValueError(
                    "IP_HASH_SALT must be set to at least 16 characters in production/staging."
                )
            if "civicshield_secret_pass" in self.DATABASE_URL:
                raise ValueError(
                    "Default database credentials are forbidden in production/staging."
                )
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production/staging.")
        elif not self.SECRET_KEY:
            self.SECRET_KEY = secrets.token_urlsafe(48)
        return self


settings = Settings()
