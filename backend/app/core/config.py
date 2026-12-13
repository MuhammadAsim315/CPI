"""Application configuration.

All settings are read from environment variables (or a ``.env`` file) and
validated at start-up by pydantic-settings. Security-relevant settings
(JWT secret, file-encryption key) are *required* in production and the
application refuses to start with insecure defaults.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_INSECURE_DEV_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------ app
    app_name: str = "Corporate Policy Intelligence - Ingestion Service"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"
    # Comma-separated in env files (NoDecode: do not try to JSON-parse it)
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])

    # ------------------------------------------------------------- database
    database_url: str = "postgresql+asyncpg://cpi:cpi@localhost:5432/cpi"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_echo: bool = False

    # --------------------------------------------------------------- qdrant
    qdrant_url: str | None = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    # ":memory:" style local mode is used in tests (qdrant_url=None, qdrant_location=":memory:")
    qdrant_location: str | None = None
    # Embedded on-disk Qdrant for Docker-free development (single process: set RUN_WORKER_IN_PROCESS=true)
    qdrant_path: str | None = None
    qdrant_collection: str = "policy_chunks"
    qdrant_upsert_batch: int = 128

    # ------------------------------------------------------------- security
    jwt_secret: SecretStr = SecretStr(_INSECURE_DEV_SECRET)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "cpi-auth"
    jwt_audience: str = "cpi-api"
    jwt_leeway_seconds: int = 10
    access_token_expire_minutes: int = 480  # one working day; logout revokes earlier
    # Anyone may create a new organisation workspace. Disable after the company is set up on-premise.
    allow_org_signup: bool = True
    password_min_length: int = 10
    login_rate_limit_per_minute: int = 10
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt original files at rest.
    file_encryption_key: SecretStr | None = None
    # Shared secret between the web portal server (e.g. on Vercel) and this API. When set, every
    # /api/v1 request must carry it in X-Internal-Key, so a publicly reachable API URL (tunnel)
    # cannot be called directly from the internet. Generate: python -c "import secrets;print(secrets.token_urlsafe(32))"
    internal_api_key: SecretStr | None = None

    # ---------------------------------------------------------- upload rules
    storage_dir: Path = Path("./data/storage")
    max_upload_mb: int = 25
    max_pdf_pages: int = 500
    max_extracted_chars: int = 5_000_000
    upload_rate_limit_per_minute: int = 30

    # --------------------------------------------------------- ingestion/NLP
    chunk_target_tokens: int = 400
    chunk_overlap_tokens: int = 50
    chunk_min_tokens: int = 40
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 32
    embedding_device: str = "cpu"
    # "presidio" (default, SRDS FR-08) or "regex" (lightweight fallback, used in tests)
    redaction_engine: Literal["presidio", "regex"] = "presidio"
    redaction_spacy_model: str = "en_core_web_sm"
    redaction_score_threshold: float = 0.6
    # "sentence-transformers" (default, SRDS FR-11) or "hashing" (deterministic test double)
    embedding_backend: Literal["sentence-transformers", "hashing"] = "sentence-transformers"

    # -------------------------------------------------------------- worker
    worker_poll_interval_seconds: float = 2.0
    worker_job_max_attempts: int = 3
    worker_lease_seconds: int = 900
    run_worker_in_process: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            if v.strip().startswith("["):
                import json

                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("file_encryption_key", "qdrant_api_key", "qdrant_url", "qdrant_path", "internal_api_key", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("jwt_secret", mode="before")
    @classmethod
    def _secret_strength(cls, v: object) -> object:
        raw = v.get_secret_value() if isinstance(v, SecretStr) else v
        if not raw or len(str(raw)) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters")
        return v

    @field_validator("internal_api_key")
    @classmethod
    def _internal_key_strength(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) < 24:
            raise ValueError("INTERNAL_API_KEY must be at least 24 characters")
        return v

    @field_validator("file_encryption_key")
    @classmethod
    def _valid_fernet_key(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None:
            from cryptography.fernet import Fernet

            try:
                Fernet(v.get_secret_value().encode())
            except Exception as exc:
                raise ValueError("FILE_ENCRYPTION_KEY must be a Fernet key (32 url-safe base64 bytes)") from exc
        return v

    @model_validator(mode="after")
    def _enforce_production_security(self) -> "Settings":
        if self.environment == "production":
            secret = self.jwt_secret.get_secret_value()
            if secret == _INSECURE_DEV_SECRET or len(secret) < 32:
                raise ValueError("JWT_SECRET must be set to a random value of >= 32 chars in production")
            if self.file_encryption_key is None:
                raise ValueError("FILE_ENCRYPTION_KEY is required in production (SR-07 encryption at rest)")
            if "*" in self.cors_origins:
                raise ValueError("Wildcard CORS origin is not allowed in production")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
