"""Interrupted uploads are removed, live ones are not, and lost files are reported."""

import asyncio
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from backend.app.db.session import AsyncSessionFactory
from backend.app.models.enums import WorkspaceRole
from backend.app.services.file_registration_worker import RegistrationWorkerOutcome
from backend.app.services.registration_storage_cleanup import measure_registration_storage_debt
from backend.app.services.storage_write_intents import (
    mark_registration_staging_writing,
    reserve_registration_staging_intents,
)
from scripts import storage_write_intent_inventory as inventory
from tests.integration.registration_support import cleanup, signed_in, sql, upload, work
from tests.integration.test_file_registration_commit_outcome_integration import (  # noqa: F401
    Registration,
    dispose_database_engine_after_module,
    registration,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")
OLD = "UPDATE storage_write_intents SET updated_at = now() - interval '2 hours' "


async def intent_states(key: str) -> set[str]:
    rows = await sql("SELECT state FROM storage_write_intents WHERE object_key = :key", key=key)
    return {str(row["state"]) for row in rows}


async def begin_upload(target: Registration) -> str:
    key = str(uuid4())
    async with AsyncSessionFactory() as session:
        await reserve_registration_staging_intents(
            session, key, reserved_bytes=1000, quota_bytes=10**12
        )
        await mark_registration_staging_writing(session, key)
    return key


async def test_upload_interrupted_by_a_crash_is_removed_after_its_age(
    registration: Registration,  # noqa: F811
) -> None:
    key = await begin_upload(registration)
    for directory in ("incoming", "ready"):
        (registration.staging.root / directory).mkdir(parents=True, exist_ok=True)
    partial = registration.staging.root / "incoming" / f"{key}.part"
    partial.write_bytes(b"half of the fi")

    await cleanup(registration).run_once()
    assert partial.exists()
    assert await intent_states(key) == {"writing"}

    await sql(OLD + "WHERE object_key = :key", key=key)
    await cleanup(registration).run_once()
    assert not partial.exists()
    assert await intent_states(key) == {"purged"}


async def test_slow_upload_is_not_mistaken_for_an_interrupted_one(
    registration: Registration,  # noqa: F811
) -> None:
    key = await begin_upload(registration)
    started, finish = asyncio.Event(), asyncio.Event()

    async def chunks() -> AsyncIterator[bytes]:
        yield b"first "
        started.set()
        await finish.wait()
        yield b"second"

    uploading = asyncio.create_task(registration.staging.stage(chunks(), key, 1000))
    async with asyncio.timeout(30):
        await started.wait()
        await sql(OLD + "WHERE object_key = :key", key=key)
        cleaning = asyncio.create_task(cleanup(registration).run_once())
        await asyncio.sleep(0.5)
        # The cleanup waits for the upload's gate and decides only afterwards.
        assert not cleaning.done()
        await sql(
            "UPDATE storage_write_intents SET updated_at = now() WHERE object_key = :key", key=key
        )
        finish.set()
        await uploading
        await cleaning
    assert registration.staging.content(key) == b"first second"


async def test_registered_content_is_never_an_interrupted_upload(
    registration: Registration,  # noqa: F811
) -> None:
    await upload(registration)
    key = registration.staging.keys[0]
    await sql(OLD + "WHERE object_key = :key", key=key)
    await cleanup(registration, abandoned_upload_seconds=1).run_once()
    assert registration.staging.content(key) == b"content"
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED


async def test_discarded_content_counts_as_debt_until_it_is_deleted(
    registration: Registration,  # noqa: F811
) -> None:
    async with AsyncSessionFactory() as session:
        before = await measure_registration_storage_debt(session)
    operation_id = (await upload(registration)).json()["id"]
    await sql(
        "UPDATE file_registration_operations SET status = 'discarded', next_attempt_at = NULL "
        "WHERE id = CAST(:id AS uuid)",
        id=operation_id,
    )
    async with AsyncSessionFactory() as session:
        assert await measure_registration_storage_debt(session) > before
    await sql(OLD + "WHERE registration_operation_id = CAST(:id AS uuid)", id=operation_id)
    await cleanup(registration).run_once()
    async with AsyncSessionFactory() as session:
        assert await measure_registration_storage_debt(session) == before


@pytest.fixture
def reconcile(registration: Registration, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]  # noqa: F811
    """Run the real maintenance command against this test's directories."""

    async def keep_engine() -> None:
        return None

    monkeypatch.setattr("backend.app.core.config.get_settings", lambda: registration.settings)
    monkeypatch.setattr("backend.app.db.session.dispose_database_engine", keep_engine)

    async def run(**options: bool) -> dict[str, dict[str, object]]:
        await inventory.run_inventory(record_orphans=True, record_run=True, **options)
        async with signed_in(registration, None, operator=True):
            response = await registration.client.get(
                "/platform/storage/findings", params={"limit": 100}
            )
        assert response.status_code == 200
        assert response.json()["last_run"] is not None
        return {item["object_key"]: item for item in response.json()["items"]}

    return run


async def test_lost_files_are_reported_until_they_are_back(
    registration: Registration,  # noqa: F811
    reconcile,  # type: ignore[no-untyped-def]
) -> None:
    await upload(registration)
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    waiting = (await upload(registration)).json()["id"]
    (asset,) = await registration.assets()
    stored = registration.staging.root.parent / "storage" / asset.storage_key
    staged = registration.staging.root / "ready" / registration.staging.keys[1]
    findings = await reconcile()
    assert asset.storage_key not in findings and staged.name not in findings

    stored.rename(stored.with_suffix(".moved"))
    staged.unlink()
    for occurrence in (1, 2):
        findings = await reconcile()
        lost = findings[asset.storage_key]
        assert (lost["kind"], lost["occurrence_count"]) == ("missing_object", occurrence)
        assert lost["file_asset_id"] == str(asset.id)
        assert lost["project_id"] == str(registration.project_id)
        assert findings[staged.name]["registration_operation_id"] == waiting
        assert findings[staged.name]["object_kind"] == "staging_ready"

    stored.with_suffix(".moved").rename(stored)
    assert asset.storage_key not in await reconcile()
    # Nothing was repaired or deleted on its own.
    (after,) = await registration.assets()
    assert after.status == asset.status


async def test_orphan_is_recorded_first_and_deleted_only_when_old_and_applied(
    registration: Registration,  # noqa: F811
    reconcile,  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = registration.staging.root.parent / "storage"
    storage.mkdir(exist_ok=True)
    orphan = storage / str(uuid4())
    orphan.write_bytes(b"unknown origin")
    apply = {"cleanup_orphans": True, "apply_cleanup": True}

    await reconcile(**apply)
    assert orphan.exists()
    assert await intent_states(orphan.name) == {"reserved"}
    await cleanup(registration, abandoned_upload_seconds=1).run_once()
    assert orphan.exists()

    await sql(
        "UPDATE storage_write_intents SET updated_at = now() - interval '2 days' "
        "WHERE object_key = :key",
        key=orphan.name,
    )
    await reconcile()
    assert orphan.exists()

    delete = inventory._delete_orphan_intent

    async def broken(*args: object) -> bool:
        raise PermissionError("The disk is read-only.")

    monkeypatch.setattr(inventory, "_delete_orphan_intent", broken)
    assert (await reconcile(**apply))[orphan.name]["kind"] == "cleanup_failed"
    assert orphan.exists()
    monkeypatch.setattr(inventory, "_delete_orphan_intent", delete)
    assert orphan.name not in await reconcile(**apply)
    assert not orphan.exists()
    assert await intent_states(orphan.name) == {"purged"}


async def test_findings_are_for_platform_operators_only(
    registration: Registration,  # noqa: F811
) -> None:
    async with signed_in(registration, WorkspaceRole.OWNER):
        response = await registration.client.get("/platform/storage/findings")
    assert response.status_code == 403
