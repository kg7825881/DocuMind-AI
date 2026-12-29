import pytest
from pydantic import SecretStr

from documind.core.settings import ApiSettings, Environment


@pytest.fixture
def settings() -> ApiSettings:
    """Settings whose addresses refuse connections. Integration tests replace them."""
    return ApiSettings(
        environment=Environment.TEST,
        database_url=SecretStr("postgresql+asyncpg://nobody:secret@127.0.0.1:1/none"),
        broker_url=SecretStr("redis://127.0.0.1:1/0"),
        cache_url=SecretStr("redis://127.0.0.1:1/1"),
        s3_bucket="test",
        s3_access_key_id=SecretStr("key"),
        s3_secret_access_key=SecretStr("secret"),
        embedding_base_url="http://127.0.0.1:1/v1",
        embedding_model="test-model",
        llm_provider="openai",
        llm_base_url="http://127.0.0.1:1/v1",
        llm_model="test-llm",
        reranker_model="test-reranker",
        access_token_secret=SecretStr("test-only-signing-key-of-sufficient-length"),
        allowed_origins=frozenset({"https://test"}),
    )
