from backend.app.core.config import Settings
from backend.app.staging.factory import create_staging_backend
from backend.app.staging.local import LocalDurableStaging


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


def test_factory_creates_local_staging_backend(tmp_path) -> None:
    settings = build_settings(
        staging_local_path=str(tmp_path / "staging"),
    )

    backend = create_staging_backend(settings)

    assert isinstance(backend, LocalDurableStaging)


def test_factory_uses_configured_staging_path(tmp_path) -> None:
    staging_path = tmp_path / "custom-staging"
    settings = build_settings(staging_local_path=str(staging_path))

    backend = create_staging_backend(settings)

    assert isinstance(backend, LocalDurableStaging)
    assert backend._root == staging_path.resolve()


def test_factory_does_not_create_staging_directories_during_construction(
    tmp_path,
) -> None:
    staging_path = tmp_path / "staging"

    settings = build_settings(staging_local_path=str(staging_path))

    create_staging_backend(settings)

    assert not staging_path.exists()
