import pytest
from backend.app.core.config import Settings
from pydantic import ValidationError


def build_settings(**overrides: object) -> Settings:
    """Create isolated settings without loading the local .env file."""

    values: dict[str, object] = {
        "postgres_password": "test-postgres-password",
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/1",
        "celery_result_backend": "redis://localhost:6379/2",
        "secret_key": "test-secret-key",
    }
    values.update(overrides)

    return Settings(_env_file=None, **values)


def test_default_max_upload_size_is_100_mib() -> None:
    settings = build_settings()

    assert settings.max_upload_size_bytes == 104857600


def test_supports_custom_max_upload_size() -> None:
    settings = build_settings(max_upload_size_bytes=52428800)

    assert settings.max_upload_size_bytes == 52428800


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_non_positive_max_upload_size(value: int) -> None:
    with pytest.raises(ValidationError):
        build_settings(max_upload_size_bytes=value)


def test_max_upload_size_can_be_configured_using_environment_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_UPLOAD_SIZE_BYTES", "209715200")

    settings = build_settings()

    assert settings.max_upload_size_bytes == 209715200
