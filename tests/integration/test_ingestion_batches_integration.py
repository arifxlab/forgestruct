"""Files of a batch keep their relative path and succeed or fail one by one."""

import asyncio
from uuid import uuid4

import pytest
from backend.app.models.enums import WorkspaceRole
from backend.app.services.file_registration_worker import RegistrationWorkerOutcome
from tests.integration.registration_support import (
    ScriptedScanner,
    open_intents,
    repeat_upload,
    scanning,
    signed_in,
    upload,
    work,
)
from tests.integration.test_file_registration_commit_outcome_integration import (  # noqa: F401
    Registration,
    dispose_database_engine_after_module,
    registration,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


def url(target: Registration, batch_id: str = "", action: str = "") -> str:
    base = f"/projects/{target.project_id}/ingestion-batches"
    return f"{base}/{batch_id}{action}" if batch_id else base


async def create(target: Registration, source_type: str = "directory", **values: object) -> str:
    response = await target.client.post(url(target), json={"source_type": source_type, **values})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def limit(target: Registration, **values: int) -> None:
    scanning(target)
    target.settings = target.settings.model_copy(update=values)


async def test_directory_keeps_paths_and_every_file_has_its_own_outcome(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    batch = await create(registration, name="Site survey", expected_file_count=3)
    paths = ["survey/a/report.txt", "survey/b/report.txt", "survey/b/Größe 1.txt"]
    for path in paths:
        response = await upload(
            registration,
            path.encode(),
            filename=path.rsplit("/", 1)[1],
            ingestion_batch_id=batch,
            relative_path=path,
        )
        assert response.status_code == 202, response.text
        assert response.json()["relative_path"] == path

    scanner = ScriptedScanner()
    assert await work(registration, scanner) == RegistrationWorkerOutcome.COMPLETED
    scanner.infected = True
    assert await work(registration, scanner) == RegistrationWorkerOutcome.QUARANTINED
    scanner.infected = False
    assert await work(registration, scanner) == RegistrationWorkerOutcome.COMPLETED

    closed = await registration.client.post(url(registration, batch, "/complete"))
    assert closed.json()["status"] == "completed"
    assert closed.json()["by_status"] == {"completed": 2, "quarantined": 1}
    assert (closed.json()["file_count"], closed.json()["expected_file_count"]) == (3, 3)
    assert closed.json()["total_bytes"] == sum(len(path.encode()) for path in paths)
    assert {asset.relative_path for asset in await registration.assets()} == {paths[0], paths[2]}
    late = await upload(registration, ingestion_batch_id=batch, relative_path="x/report.txt")
    assert late.status_code == 409


@pytest.mark.parametrize(
    "path",
    [
        "../report.txt",
        "a/../report.txt",
        "/etc/report.txt",
        "a//report.txt",
        "C:/a/report.txt",
        "a\\report.txt",
        "a/./report.txt",
        "a/other.txt",
        "a\n/report.txt",
        "a/" * 40 + "report.txt",
        "a" * 1100 + "/report.txt",
    ],
)
async def test_unsafe_relative_path_is_refused_and_leaves_nothing(
    registration: Registration,  # noqa: F811
    path: str,
) -> None:
    batch = await create(registration)
    response = await upload(registration, ingestion_batch_id=batch, relative_path=path)
    assert response.status_code == 422, response.text
    assert await registration.operations() == []
    assert registration.staging.content(registration.staging.keys[0]) is None


async def test_batch_rules_reject_one_file_without_affecting_the_others(
    registration: Registration,  # noqa: F811
) -> None:
    limit(registration, batch_max_files=2, batch_max_total_bytes=20)
    batch = await create(registration)

    async def add(path: str, content: bytes = b"12345"):  # type: ignore[no-untyped-def]
        return await upload(
            registration, content, ingestion_batch_id=batch, relative_path=f"{path}/report.txt"
        )

    assert (await add("a")).status_code == 202
    duplicate = await add("a")
    assert duplicate.status_code == 409
    assert "already contains" in duplicate.json()["error"]["message"]
    assert (await add("b", b"x" * 16)).status_code == 409
    missing_path = await upload(registration, ingestion_batch_id=batch)
    assert missing_path.status_code == 422
    assert (await add("b")).status_code == 202
    assert (await add("c")).status_code == 409
    assert len(await registration.operations()) == 2
    too_many = await registration.client.post(
        url(registration), json={"source_type": "multiple_files", "expected_file_count": 3}
    )
    assert too_many.status_code == 422


async def test_concurrent_uploads_cannot_exceed_the_batch_limit(
    registration: Registration,  # noqa: F811
) -> None:
    limit(registration, batch_max_files=3)
    batch = await create(registration)
    responses = await asyncio.gather(
        *(
            registration.client.post(
                f"/projects/{registration.project_id}/files",
                files={"upload": ("report.txt", b"content", "text/plain")},
                data={"ingestion_batch_id": batch, "relative_path": f"{number}/report.txt"},
                headers={"Idempotency-Key": f"parallel-{uuid4()}"},
            )
            for number in range(8)
        )
    )
    assert sorted(response.status_code for response in responses) == [202] * 3 + [409] * 5
    assert len(await registration.operations()) == 3


async def test_repeated_upload_returns_the_same_file_but_not_for_another_path(
    registration: Registration,  # noqa: F811
) -> None:
    batch = await create(registration)
    values = {"ingestion_batch_id": batch, "relative_path": "a/report.txt"}
    first = await upload(registration, **values)
    again = await repeat_upload(registration, **values)
    assert again.json()["id"] == first.json()["id"]
    other = await repeat_upload(registration, **(values | {"relative_path": "b/report.txt"}))
    assert other.status_code == 409
    assert len(await registration.operations()) == 1


async def test_cancel_keeps_registered_files_and_discards_waiting_ones(
    registration: Registration,  # noqa: F811
) -> None:
    async with signed_in(registration, WorkspaceRole.MEMBER):
        batch = await create(registration)
        ids = [
            (
                await upload(
                    registration, ingestion_batch_id=batch, relative_path=f"{name}/report.txt"
                )
            ).json()["id"]
            for name in "ab"
        ]
        assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
        response = await registration.client.post(url(registration, batch, "/cancel"))
        again = await registration.client.post(url(registration, batch, "/cancel"))
    assert response.json()["status"] == "cancelled"
    assert response.json()["by_status"] == {"completed": 1, "discarded": 1}
    assert again.status_code == 409
    assert len(await registration.assets()) == 1
    assert await open_intents(ids[1]) == set()
    assert registration.staging.content(registration.staging.keys[1]) is None


async def test_batches_follow_project_permissions(
    registration: Registration,  # noqa: F811
) -> None:
    batch = await create(registration)
    async with signed_in(registration, WorkspaceRole.VIEWER):
        assert (await registration.client.get(url(registration, batch))).status_code == 200
        assert (await registration.client.get(url(registration))).json()["total"] == 1
        for action in ("", "/complete", "/cancel"):
            target = url(registration, batch, action) if action else url(registration)
            body = {"source_type": "directory"}
            assert (await registration.client.post(target, json=body)).status_code == 403
    async with signed_in(registration, None):
        assert (await registration.client.get(url(registration, batch))).status_code == 404
    async with signed_in(registration, WorkspaceRole.OWNER):
        assert (await registration.client.get(url(registration, str(uuid4())))).status_code == 404
        empty = await registration.client.post(url(registration, batch, "/complete"))
        assert empty.status_code == 409
