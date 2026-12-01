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


def test_default_staging_path_is_separate_from_storage() -> None:
    settings = build_settings()

    assert settings.storage_local_path == "./data/storage"
    assert settings.staging_local_path == "./data/staging"


def test_supports_custom_staging_path(tmp_path) -> None:
    staging_path = tmp_path / "custom-staging"

    settings = build_settings(staging_local_path=str(staging_path))

    assert settings.staging_local_path == str(staging_path)


def test_rejects_empty_staging_path() -> None:
    with pytest.raises(ValidationError, match="STAGING_LOCAL_PATH"):
        build_settings(staging_local_path="   ")


def test_rejects_identical_staging_and_storage_paths(tmp_path) -> None:
    shared_path = tmp_path / "shared"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(shared_path),
            staging_local_path=str(shared_path),
        )


def test_rejects_staging_nested_inside_storage(tmp_path) -> None:
    storage_path = tmp_path / "data" / "storage"
    staging_path = storage_path / "staging"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(storage_path),
            staging_local_path=str(staging_path),
        )


def test_rejects_storage_nested_inside_staging(tmp_path) -> None:
    staging_path = tmp_path / "data" / "staging"
    storage_path = staging_path / "storage"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(storage_path),
            staging_local_path=str(staging_path),
        )


def test_accepts_sibling_staging_and_storage_directories(tmp_path) -> None:
    settings = build_settings(
        storage_local_path=str(tmp_path / "storage"),
        staging_local_path=str(tmp_path / "staging"),
    )

    assert settings.storage_local_path == str(tmp_path / "storage")
    assert settings.staging_local_path == str(tmp_path / "staging")


def test_staging_path_can_be_configured_using_environment_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    staging_path = tmp_path / "environment-staging"
    monkeypatch.setenv("STAGING_LOCAL_PATH", str(staging_path))

    settings = build_settings()

    assert settings.staging_local_path == str(staging_path)
