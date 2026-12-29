"""Stopped registrations are recovered or discarded on purpose, once, and with a record of it."""

import asyncio
from uuid import UUID, uuid4

import pytest
from backend.app.db.session import AsyncSessionFactory
from backend.app.models.enums import FileRegistrationStatus, WorkspaceRole
from backend.app.services.file_registration_claim import claim_next_registration
from backend.app.services.file_registration_completion import (
    RegistrationCompletionLeaseLostError,
    complete_file_registration,
)
from backend.app.services.file_registration_worker import RegistrationWorkerOutcome
from backend.app.services.registration_recovery import (
    RegistrationNotEligibleError,
    discard_registration,
    retry_registration,
)
from backend.app.storage.types import StoredObjectMetadata
from tests.integration.registration_support import (
    cleanup,
    open_intents,
    repeat_upload,
    signed_in,
    sql,
    upload,
    work,
)
from tests.integration.test_file_registration_commit_outcome_integration import (  # noqa: F401
    Registration,
    dispose_database_engine_after_module,
    registration,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def stop(operation_id: str, status: str = "needs_attention", **values: object) -> None:
    """Put a registration where a worker leaves it after its last attempt."""

    await sql(
        "UPDATE file_registration_operations SET status = :status, attempt_count = 8, "
        "last_error_code = 'storage_unavailable', last_error = 'Storage failed.' "
        "WHERE id = CAST(:id AS uuid)",
        id=operation_id,
        status=status,
    )


async def events_of(operation_id: str) -> list[object]:
    rows = await sql(
        "SELECT action FROM registration_events WHERE operation_id = CAST(:id AS uuid) "
        "ORDER BY created_at",
        id=operation_id,
    )
    return [row["action"] for row in rows]


def path(target: Registration, operation_id: str, action: str = "") -> str:
    return f"/projects/{target.project_id}/file-registrations/{operation_id}{action}"


@pytest.mark.parametrize("status", ["needs_attention", "failed"])
async def test_stopped_registration_completes_after_an_explicit_retry(
    registration: Registration,  # noqa: F811
    status: str,
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    await stop(operation_id, status)
    assert await work(registration) == RegistrationWorkerOutcome.NO_WORK

    async with signed_in(registration, WorkspaceRole.MEMBER) as user_id:
        response = await registration.client.post(
            path(registration, operation_id, "/retry"), json={"reason": "Disk was replaced."}
        )
        events = await registration.client.get(path(registration, operation_id, "/events"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["attempt_count"]) == ("pending", 0)
    assert body["last_error_code"] is None
    (event,) = events.json()
    assert event["action"] == "retry_requested"
    assert event["actor_user_id"] == str(user_id)
    assert (event["previous_status"], event["new_status"]) == (status, "pending")
    assert event["error_code"] == "storage_unavailable"
    assert event["reason"] == "Disk was replaced."

    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    assert len(await registration.assets()) == 1
    assert await open_intents(operation_id) == {"persistent_storage"}


async def test_retry_completes_from_the_published_copy_when_staging_is_gone(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    (asset,) = await registration.assets()
    # The state after a crash between publication and completion, with a lost staging volume.
    await sql(
        "UPDATE storage_write_intents SET file_asset_id = NULL, "
        "registration_operation_id = CAST(:id AS uuid) "
        "WHERE file_asset_id = :asset_id",
        id=operation_id,
        asset_id=asset.id,
    )
    await sql("DELETE FROM file_assets WHERE id = :id", id=asset.id)
    await stop(operation_id)

    async with signed_in(registration, WorkspaceRole.OWNER):
        response = await registration.client.post(
            path(registration, operation_id, "/retry"), json={}
        )

    assert response.status_code == 200, response.text
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    (again,) = await registration.assets()
    assert again.storage_key == asset.storage_key


async def test_retry_is_refused_when_the_content_no_longer_exists(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    await stop(operation_id)
    await sql(
        "UPDATE storage_write_intents SET state = 'purged', purged_at = now() "
        "WHERE registration_operation_id = CAST(:id AS uuid)",
        id=operation_id,
    )

    async with signed_in(registration, WorkspaceRole.OWNER):
        response = await registration.client.post(
            path(registration, operation_id, "/retry"), json={}
        )

    assert response.status_code == 409
    assert "upload the file again" in response.text
    (operation,) = await registration.operations()
    assert operation.status == FileRegistrationStatus.NEEDS_ATTENTION
    assert await events_of(operation_id) == []


async def test_retry_with_a_lost_file_stops_again_instead_of_publishing(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    await stop(operation_id)
    (registration.staging.root / "ready" / registration.staging.keys[0]).unlink()

    async with signed_in(registration, WorkspaceRole.OWNER):
        response = await registration.client.post(
            path(registration, operation_id, "/retry"), json={}
        )

    assert response.status_code == 200
    outcome = await work(registration)
    assert outcome != RegistrationWorkerOutcome.COMPLETED
    assert await registration.assets() == []


@pytest.mark.parametrize("status", ["pending", "completed"])
async def test_running_or_finished_registration_cannot_be_retried(
    registration: Registration,  # noqa: F811
    status: str,
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    if status == "completed":
        await work(registration)
    async with signed_in(registration, WorkspaceRole.OWNER):
        retry = await registration.client.post(path(registration, operation_id, "/retry"), json={})
    assert retry.status_code == 409


async def test_only_project_writers_and_operators_can_act(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    await stop(operation_id)
    actions = [path(registration, operation_id, action) for action in ("/retry", "/discard")]
    platform = [f"/platform/file-registrations/{operation_id}{a}" for a in ("/retry", "/discard")]

    async with signed_in(registration, WorkspaceRole.VIEWER):
        assert (await registration.client.get(path(registration, operation_id))).status_code == 200
        for url in actions + platform:
            assert (await registration.client.post(url, json={})).status_code == 403
    async with signed_in(registration, None):
        assert (await registration.client.get(path(registration, operation_id))).status_code == 404
        for url in actions:
            assert (await registration.client.post(url, json={})).status_code == 404
    async with signed_in(registration, WorkspaceRole.OWNER):
        for url in [*platform]:
            assert (await registration.client.post(url, json={})).status_code == 403
        assert (await registration.client.get("/platform/file-registrations")).status_code == 403
        foreign = f"/projects/{registration.project_id}/file-registrations/{uuid4()}/retry"
        assert (await registration.client.post(foreign, json={})).status_code == 404

    async with signed_in(registration, None, operator=True):
        listed = await registration.client.get(
            "/platform/file-registrations", params={"status": "needs_attention"}
        )
        assert operation_id in [item["id"] for item in listed.json()["items"]]
        assert (await registration.client.post(platform[0], json={})).status_code == 200


async def test_registrations_are_listed_by_status_and_page(
    registration: Registration,  # noqa: F811
) -> None:
    ids = [(await upload(registration)).json()["id"] for _ in range(3)]
    await stop(ids[1])
    async with signed_in(registration, WorkspaceRole.VIEWER):
        url = f"/projects/{registration.project_id}/file-registrations"
        everything = (await registration.client.get(url, params={"limit": 2})).json()
        rest = (await registration.client.get(url, params={"limit": 2, "offset": 2})).json()
        stopped = (
            await registration.client.get(url, params={"status": ["needs_attention", "failed"]})
        ).json()
    assert everything["total"] == 3
    assert [item["id"] for item in everything["items"] + rest["items"]] == ids[::-1]
    assert [item["id"] for item in stopped["items"]] == [ids[1]]


async def test_discard_deletes_the_content_and_keeps_the_key_closed(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    staging_key = registration.staging.keys[0]
    await stop(operation_id)

    async with signed_in(registration, WorkspaceRole.MEMBER):
        response = await registration.client.post(
            path(registration, operation_id, "/discard"), json={"reason": "Wrong file."}
        )
        again = await registration.client.post(
            path(registration, operation_id, "/discard"), json={}
        )

    assert response.json()["status"] == "discarded"
    assert again.status_code == 409
    assert registration.staging.content(staging_key) is None
    assert await open_intents(operation_id) == set()
    assert await work(registration) == RegistrationWorkerOutcome.NO_WORK

    # A late repetition of the original request reports the decision and stores nothing.
    repeated = await repeat_upload(registration)
    assert repeated.status_code == 202
    assert (repeated.json()["id"], repeated.json()["status"]) == (operation_id, "discarded")
    assert registration.staging.content(registration.staging.keys[-1]) is None
    assert await registration.assets() == []


async def test_failed_deletion_after_discard_is_retried_later(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    staging_key = registration.staging.keys[0]

    async def broken(*args: object) -> bool:
        raise PermissionError("The disk is read-only.")

    with monkeypatch.context() as patch:
        patch.setattr(registration.staging, "delete_ready_with_intent", broken)
        async with signed_in(registration, WorkspaceRole.MEMBER):
            response = await registration.client.post(
                path(registration, operation_id, "/discard"), json={}
            )
        assert response.json()["status"] == "discarded"
        assert registration.staging.content(staging_key) is not None
        assert "staging_ready" in await open_intents(operation_id)
        await sql("UPDATE storage_write_intents SET updated_at = now() - interval '1 hour'")
        assert (await cleanup(registration).run_once()).failed == 1

    # The failed attempt moved the schedule, so nothing happens before the delay has passed.
    assert (await cleanup(registration).run_once()).claimed_count == 0
    await sql("UPDATE storage_write_intents SET updated_at = now() - interval '1 hour'")
    assert (await cleanup(registration).run_once()).deleted == 1
    assert registration.staging.content(staging_key) is None
    assert await open_intents(operation_id) == set()


async def test_discard_also_deletes_a_leftover_incoming_link(
    registration: Registration,  # noqa: F811
) -> None:
    """The leftover keeps counting against the staging quota until it is really gone."""

    operation_id = (await upload(registration)).json()["id"]
    staging_key = registration.staging.keys[0]
    leftover = registration.staging.root / "incoming" / f"{staging_key}.part"
    leftover.hardlink_to(registration.staging.root / "ready" / staging_key)

    async with signed_in(registration, WorkspaceRole.MEMBER):
        response = await registration.client.post(
            path(registration, operation_id, "/discard"), json={}
        )
    assert response.json()["status"] == "discarded"
    assert registration.staging.content(staging_key) is None
    if leftover.exists():
        assert await open_intents(operation_id) == {"staging_incoming"}
        await sql("UPDATE storage_write_intents SET updated_at = now() - interval '1 hour'")
        assert (await cleanup(registration).run_once()).deleted == 1
    assert not leftover.exists()
    assert await open_intents(operation_id) == set()


async def test_concurrent_decisions_have_one_winner(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = UUID((await upload(registration)).json()["id"])
    await stop(str(operation_id))
    async with signed_in(registration, WorkspaceRole.OWNER) as user_id:

        async def decide(discard: bool) -> str:
            async with AsyncSessionFactory() as session:
                if discard:
                    result = await discard_registration(
                        session,
                        operation_id,
                        project_id=None,
                        actor_user_id=user_id,
                        may_manage_quarantine=True,
                    )
                else:
                    result = await retry_registration(
                        session,
                        operation_id,
                        project_id=None,
                        actor_user_id=user_id,
                        may_manage_quarantine=True,
                        scanning_enabled=True,
                    )
                return result.status.value

        # A discard may legitimately follow a retry, but the same decision never counts twice.
        retries = await asyncio.gather(*(decide(False) for _ in range(5)), return_exceptions=True)
        discards = await asyncio.gather(*(decide(True) for _ in range(5)), return_exceptions=True)

    for results, status in ((retries, "pending"), (discards, "discarded")):
        assert results.count(status) == 1
        assert sum(isinstance(item, RegistrationNotEligibleError) for item in results) == 4
    assert await events_of(str(operation_id)) == ["retry_requested", "discarded"]


async def test_worker_from_before_the_recovery_cannot_finalize(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    async with AsyncSessionFactory() as session:
        stale = await claim_next_registration(
            session, worker_id="stale", lease_seconds=300, max_attempts=8
        )
    assert stale is not None and str(stale.operation_id) == operation_id
    async with signed_in(registration, WorkspaceRole.OWNER):
        busy = await registration.client.post(path(registration, operation_id, "/discard"), json={})
        assert busy.status_code == 409  # Its lease is still valid.
        await sql(
            "UPDATE file_registration_operations SET status = 'needs_attention', "
            "lease_owner = NULL, lease_expires_at = NULL WHERE id = CAST(:id AS uuid)",
            id=operation_id,
        )
        retry = await registration.client.post(path(registration, operation_id, "/retry"), json={})
        assert retry.status_code == 200

    # Even the same worker name with a fresh lease cannot use the old generation.
    async with AsyncSessionFactory() as session:
        current = await claim_next_registration(
            session, worker_id="stale", lease_seconds=300, max_attempts=8
        )
    assert current is not None and current.lease_generation > stale.lease_generation
    async with AsyncSessionFactory() as session:
        with pytest.raises(RegistrationCompletionLeaseLostError):
            await complete_file_registration(
                session, stale, StoredObjectMetadata(stale.storage_key, 7, stale.sha256)
            )
    assert await registration.assets() == []
