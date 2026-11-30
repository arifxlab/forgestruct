import pytest
from backend.app.core.config import Settings
from backend.app.storage.factory import (
    UnsupportedStorageBackendError,
    create_storage_backend,
)
from backend.app.storage.local import LocalStorageBackend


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


def test_factory_creates_local_storage_backend(tmp_path) -> None:
    settings = build_settings(
        storage_backend="local",
        storage_local_path=str(tmp_path / "storage"),
    )

    backend = create_storage_backend(settings)

    assert isinstance(backend, LocalStorageBackend)


def test_factory_uses_configured_local_path(tmp_path) -> None:
    storage_path = tmp_path / "custom-storage"
    settings = build_settings(storage_local_path=str(storage_path))

    backend = create_storage_backend(settings)

    assert isinstance(backend, LocalStorageBackend)
    assert backend._root == storage_path.resolve()


def test_factory_rejects_unimplemented_s3_backend() -> None:
    settings = build_settings(storage_backend="s3")

    with pytest.raises(
        UnsupportedStorageBackendError,
        match="s3.*not implemented",
    ):
        create_storage_backend(settings)


def test_factory_does_not_create_storage_directory_during_construction(
    tmp_path,
) -> None:
    storage_path = tmp_path / "storage"
    settings = build_settings(storage_local_path=str(storage_path))

    create_storage_backend(settings)

    assert not storage_path.exists()
