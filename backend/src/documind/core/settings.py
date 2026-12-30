"""Application configuration, read once from environment variables."""

from enum import StrEnum
from functools import lru_cache
from typing import Any, Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Every setting is an environment variable prefixed with ``DOCUMIND_``.

    Values that differ between deployments have no default, so a missing one
    stops the process at startup instead of failing later.
    """

    model_config = SettingsConfigDict(
        env_prefix="DOCUMIND_",
        extra="ignore",
        # Compose passes optional settings that are not set as empty text.
        env_ignore_empty=True,
    )

    environment: Environment
    log_level: str = "INFO"

    # The runtime role, which is subject to row-level security. Never the owner.
    database_url: SecretStr
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)
    database_connect_timeout_seconds: float = Field(default=5, gt=0)
    database_statement_timeout_ms: int = Field(default=15_000, ge=0)

    # Separate Redis databases, so clearing the cache cannot drop queued jobs.
    broker_url: SecretStr
    cache_url: SecretStr

    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str
    s3_access_key_id: SecretStr
    s3_secret_access_key: SecretStr

    # Any OpenAI-compatible service, such as Ollama. Documents embedded with one model
    # are invisible to searches with another, so changing it means reprocessing.
    embedding_base_url: str
    embedding_model: str
    embedding_api_key: SecretStr | None = None
    embedding_timeout_seconds: float = Field(default=120, gt=0)
    embedding_batch_size: int = Field(default=8, ge=1)
    # Text put before questions, but not documents. By default, what the model's makers advise.
    embedding_query_prefix: str | None = None

    # The isolated service that opens uploaded files.
    parser_url: str = "http://parser:8080"

    # Deleted documents can be restored for this long. Zero erases them right away.
    deleted_retention_days: int = Field(default=30, ge=0)
    # Files of replaced versions that are kept, so they can be restored.
    kept_versions: int = Field(default=5, ge=0)

    health_check_timeout_seconds: float = Field(default=2, gt=0)

    @property
    def is_deployed(self) -> bool:
        return self.environment in (Environment.STAGING, Environment.PRODUCTION)


class ApiSettings(Settings):
    """Needed only by the API, so the worker never holds the signing key."""

    # Changing it is safe: browsers get a new access token from their refresh cookie.
    access_token_secret: SecretStr = Field(min_length=32)
    access_token_minutes: int = Field(default=10, ge=1, le=60)
    # A session ends after this long without use, and at the limit regardless.
    session_idle_days: int = Field(default=14, ge=1)
    session_max_days: int = Field(default=90, ge=1)

    # Browser origins allowed to use the refresh cookie, such as https://documind.example.
    allowed_origins: frozenset[str]

    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)

    login_window_seconds: int = Field(default=15 * 60, ge=1)
    login_attempts_per_account: int = Field(default=10, ge=1)
    # Generous, because a whole office can share one address.
    login_attempts_per_ip: int = Field(default=100, ge=1)

    # Writes the answers. "openai" is any compatible service, such as Ollama or vLLM.
    # A hosted model receives the question and passages the person can read.
    llm_provider: Literal["openai", "anthropic"]
    llm_model: str
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    # Extra fields for each request, such as {"temperature": 0}.
    llm_options: dict[str, Any] = {}
    # Turns follow-up questions into complete ones. A small model is enough.
    rewrite_model: str | None = None
    # The longest silence allowed. A local model may first need to load.
    llm_timeout_seconds: float = Field(default=120, gt=0)

    # Any service with a Cohere-style /rerank endpoint. Search works without one, less well.
    reranker_base_url: str | None = None
    reranker_model: str = ""
    reranker_api_key: SecretStr | None = None
    reranker_timeout_seconds: float = Field(default=10, gt=0)

    answer_timeout_seconds: int = Field(default=300, ge=1)
    questions_per_minute: int = Field(default=15, ge=1)
    # Limits what a hosted model can cost. Counted from midnight UTC.
    daily_tokens_per_user: int = Field(default=1_000_000, ge=0)
    daily_tokens_per_organization: int = Field(default=10_000_000, ge=0)

    @model_validator(mode="after")
    def _require_https_when_deployed(self) -> Self:
        if self.is_deployed and not all(o.startswith("https://") for o in self.allowed_origins):
            raise ValueError("allowed_origins must use https outside local development")
        return self


class MigrationSettings(BaseSettings):
    """Read only by migrations and operator commands, so services never hold
    owner credentials."""

    model_config = SettingsConfigDict(env_prefix="DOCUMIND_", extra="ignore")

    migration_database_url: SecretStr
    # Where people open the app, for one-time links.
    web_url: str = "http://localhost:8080"


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_api_settings() -> ApiSettings:
    return ApiSettings()
