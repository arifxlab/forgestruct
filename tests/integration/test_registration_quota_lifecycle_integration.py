"""The staging quota limits what is admitted, never what was already accepted.

Uploads go through the real endpoint, so every reservation here is one the application made.
"""

from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.core import config
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.main import app
from backend.app.models.enums import FileRegistrationStatus
from backend.app.services.file_registration_worker import RegistrationWorkerOutcome
from backend.app.services.registration_staging_recovery import RegistrationStagingRecovery
from backend.app.services.storage_write_intents import (
    StorageWriteIntentError,
    mark_registration_staging_published,
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from scripts.storage_write_intent_inventory import run_inventory
from sqlalchemy import text
from tests.integration.test_file_registration_commit_outcome_integration import (  # noqa: F401
    Registration,
    dispose_database_engine_after_module,
    registration,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")
BODY = b"x" * 60


def use_quota(target: Registration, quota: int) -> None:
    target.settings = target.settings.model_copy(
        update={"staging_total_quota_bytes": quota, "max_upload_size_bytes": 100}
    )
    app.dependency_overrides[get_settings] = lambda: target.settings


async def upload(target: Registration) -> int:
    target.key = f"quota-{uuid4()}"
    return (await target.upload(BODY)).status_code


async def work(target: Registration) -> RegistrationWorkerOutcome:
    return (await target.worker(AsyncSessionFactory).run_once()).outcome


async def sql(statement: str, **values: object) -> list[dict[str, object]]:
    async with AsyncSessionFactory() as session, session.begin():
        result = await session.execute(text(statement), values)
        return [dict(row._mapping) for row in result] if result.returns_rows else []


async def reserved_staging_bytes() -> int:
    """What the quota counts for owned uploads: one physical file per staging key."""
    rows = await sql(
        "SELECT object_key, max(size_bytes) AS size FROM storage_write_intents "
        "WHERE object_kind IN ('staging_ready', 'staging_incoming') AND state <> 'purged' "
        "GROUP BY object_key"
    )
    return sum(int(str(row["size"])) for row in rows)


@pytest_asyncio.fixture(loop_scope="module", autouse=True)
async def empty_tables() -> None:
    assert await sql("SELECT 1 FROM storage_write_intents") == []


async def test_accepted_file_completes_after_the_quota_is_lowered(
    registration: Registration,  # noqa: F811
) -> None:
    use_quota(registration, 300)
    assert await upload(registration) == 202
    assert await upload(registration) == 202
    assert await reserved_staging_bytes() == 2 * len(BODY)

    use_quota(registration, 100)
    assert await upload(registration) == 507
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED

    # Both reservations are released exactly once, and only then is there room again.
    assert await reserved_staging_bytes() == 0
    assert await upload(registration) == 202
    assert await reserved_staging_bytes() == len(BODY)


async def test_accepted_file_completes_after_orphans_fill_the_quota(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_quota(registration, 300)
    assert await upload(registration) == 202
    for _ in range(5):
        key = str(uuid4())
        registration.staging.keys.append(key)
        (registration.staging.root / "ready" / key).write_bytes(BODY)
    monkeypatch.setattr(config, "get_settings", lambda: registration.settings)
    await run_inventory(record_orphans=True, reconcile_sizes=True)

    assert await upload(registration) == 507
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED


async def test_accepted_file_completes_while_usage_is_unknown(
    registration: Registration,  # noqa: F811
) -> None:
    use_quota(registration, 300)
    assert await upload(registration) == 202
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    (old,) = await registration.operations()
    assert await upload(registration) == 202

    # Give the completed registration the rows that a release without incoming intents left.
    await sql(
        "DELETE FROM storage_write_intents WHERE registration_operation_id = :id "
        "AND object_kind = 'staging_incoming'",
        id=old.id,
    )
    await sql(
        "UPDATE storage_write_intents SET write_started_at = NULL, "
        "updated_at = now() - interval '1 day' "
        "WHERE registration_operation_id = :id AND object_kind = 'staging_ready'",
        id=old.id,
    )

    assert await upload(registration) == 507
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED

    recovery = RegistrationStagingRecovery(
        AsyncSessionFactory, registration.staging, retry_seconds=300
    )
    await recovery.run_once()
    assert await upload(registration) == 202


async def test_accepted_file_with_changed_content_is_still_rejected(
    registration: Registration,  # noqa: F811
) -> None:
    use_quota(registration, 300)
    assert await upload(registration) == 202
    use_quota(registration, 50)
    path = registration.staging.root / "ready" / registration.staging.keys[-1]
    path.chmod(0o600)
    path.write_bytes(BODY[:-1] + b"y")

    assert await work(registration) == RegistrationWorkerOutcome.NEEDS_ATTENTION
    (operation,) = await registration.operations()
    assert operation.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert await registration.assets() == []


async def test_publication_cannot_use_more_than_its_reservation(
    registration: Registration,  # noqa: F811
) -> None:
    key = str(uuid4())
    registration.staging.keys.append(key)
    async with AsyncSessionFactory() as session:
        await reserve_registration_staging_intents(session, key, reserved_bytes=50, quota_bytes=300)
        await mark_registration_staging_writing(session, key)
        with pytest.raises(StorageWriteIntentError, match="exceeds its reservation"):
            await mark_registration_staging_published(session, key, size_bytes=51)
    assert await reserved_staging_bytes() == 50
