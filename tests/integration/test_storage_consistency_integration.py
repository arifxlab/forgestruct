"""Interrupted uploads are removed, live ones are not, and lost files are reported."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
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
from backend.app.staging.types import StagedObject
from httpx import Response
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


@pytest.mark.parametrize("stopped", ["while writing", "between linking and accounting"])
async def test_upload_interrupted_by_a_crash_is_removed_after_its_age(
    registration: Registration,  # noqa: F811
    stopped: str,
) -> None:
    key = await begin_upload(registration)
    for directory in ("incoming", "ready"):
        (registration.staging.root / directory).mkdir(parents=True, exist_ok=True)
    partial = registration.staging.root / "incoming" / f"{key}.part"
    partial.write_bytes(b"half of the fi")
    ready = registration.staging.root / "ready" / key
    if stopped != "while writing":
        ready.hardlink_to(partial)

    await cleanup(registration).run_once()
    assert partial.exists()
    assert await intent_states(key) == {"writing"}

    await sql(OLD + "WHERE object_key = :key", key=key)
    await cleanup(registration).run_once()
    assert not partial.exists() and not ready.exists()
    assert await intent_states(key) == {"purged"}


@dataclass
class PausedUpload:
    """A real upload request that stops after its first chunk while it holds the staging gate."""

    request: asyncio.Task[Response]
    key: str
    finish: asyncio.Event
    staged: asyncio.Event
    """The write is finished and its gate released, but the route has not continued yet."""
    resume_route: asyncio.Event
    cleanup_reached_gate: asyncio.Event

    async def complete(self) -> Response:
        self.finish.set()
        self.resume_route.set()
        return await self.request


async def begin_paused_upload(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> PausedUpload:
    started, finish = asyncio.Event(), asyncio.Event()
    staged, resume_route, reached_gate = asyncio.Event(), asyncio.Event(), asyncio.Event()
    staging = registration.staging
    stage, delete_incoming = staging.stage, staging.delete_incoming_with_intent

    async def chunks(_upload: object) -> AsyncIterator[bytes]:
        yield b"first "
        started.set()
        await finish.wait()
        yield b"second"

    async def stage_then_hold_the_route(*args: Any, **kwargs: Any) -> StagedObject:
        result = await stage(*args, **kwargs)
        staged.set()
        await resume_route.wait()
        return result

    async def report_then_delete(*args: Any, **kwargs: Any) -> bool:
        reached_gate.set()
        return await delete_incoming(*args, **kwargs)

    monkeypatch.setattr("backend.app.api.file_registration._upload_chunks", chunks)
    monkeypatch.setattr(staging, "stage", stage_then_hold_the_route)
    monkeypatch.setattr(staging, "delete_incoming_with_intent", report_then_delete)
    request = asyncio.create_task(upload(registration, b"first second"))
    async with asyncio.timeout(30):
        await started.wait()
    return PausedUpload(request, staging.keys[-1], finish, staged, resume_route, reached_gate)


async def test_cleanup_waiting_for_a_slow_upload_cannot_delete_it_afterwards(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cleanup gets the gate between the end of the write and the route's next step."""

    paused_upload = await begin_paused_upload(registration, monkeypatch)
    key = paused_upload.key
    assert await intent_states(key) == {"writing"}
    await sql(OLD + "WHERE object_key = :key", key=key)
    async with asyncio.timeout(30):
        cleaning = asyncio.create_task(cleanup(registration).run_once())
        await paused_upload.cleanup_reached_gate.wait()
        await asyncio.sleep(0.5)
        assert not cleaning.done()

        # Nothing refreshes the intents here: that is the application's own task.
        paused_upload.finish.set()
        await paused_upload.staged.wait()
        await cleaning
        assert registration.staging.content(key) == b"first second"
        # The reservation of the maximum size was already replaced under the gate.
        intents = await sql(
            "SELECT object_kind, state, size_bytes FROM storage_write_intents "
            "WHERE object_key = :key ORDER BY object_kind",
            key=key,
        )
        assert [tuple(intent.values()) for intent in intents] == [
            ("staging_incoming", "purged", 12),
            ("staging_ready", "published", 12),
        ]

        response = await paused_upload.complete()
    assert response.status_code == 202, response.text
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED


@pytest.mark.parametrize("waiting", ["for its content", "for admission"])
async def test_live_upload_keeps_renewing_its_activity(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    waiting: str,
) -> None:
    """However long a live request takes, the cleanup neither waits for it nor deletes its file."""

    monkeypatch.setattr("backend.app.api.file_registration._UPLOAD_ACTIVITY_INTERVAL_SECONDS", 0.05)
    paused = await begin_paused_upload(registration, monkeypatch)
    try:
        async with asyncio.timeout(30):
            if waiting == "for admission":
                paused.finish.set()
                await paused.staged.wait()
            await sql(OLD + "WHERE object_key = :key", key=paused.key)
            while await sql(
                "SELECT 1 FROM storage_write_intents WHERE object_key = :key "
                "AND state <> 'purged' AND updated_at < now() - interval '1 hour'",
                key=paused.key,
            ):
                await asyncio.sleep(0.05)
            await cleanup(registration).run_once()
            assert not paused.cleanup_reached_gate.is_set()
    finally:
        response = await paused.complete()
    assert response.status_code == 202, response.text
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED

    # A finished request must not go on renewing.
    await sql(OLD + "WHERE object_key = :key", key=paused.key)
    await asyncio.sleep(0.3)
    assert await sql(
        "SELECT 1 FROM storage_write_intents WHERE object_key = :key "
        "AND updated_at < now() - interval '1 hour'",
        key=paused.key,
    )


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
