"""Real users, a scriptable scanner and small helpers for registration tests.

Import `Registration`, `registration` and `dispose_database_engine_after_module` from
test_file_registration_commit_outcome_integration next to this module.
"""

import hashlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_writer
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.main import app
from backend.app.models.enums import WorkspaceRole
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.scanning.protocols import MalwareScanReport
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.registration_storage_cleanup import RegistrationStorageCleanup
from httpx import Response
from sqlalchemy import text
from tests.integration.test_file_registration_commit_outcome_integration import Registration

ENGINE = "ClamAV test/1/today"


class ScriptedScanner:
    """Give a set answer, about the bytes that are really in the file."""

    def __init__(self) -> None:
        self.infected = False
        self.error: Exception | None = None
        self.scanned = 0
        self.during_scan: Callable[[], object] | None = None

    async def check(self) -> str:
        return ENGINE

    async def scan(self, path: Path) -> MalwareScanReport:
        self.scanned += 1
        if self.during_scan is not None:
            await self.during_scan()  # type: ignore[misc]
        if self.error is not None:
            raise self.error
        return MalwareScanReport(
            infected=self.infected,
            engine=ENGINE,
            signature="Eicar-Test-Signature" if self.infected else None,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


async def sql(statement: str, **values: object) -> list[dict[str, object]]:
    async with AsyncSessionFactory() as session, session.begin():
        result = await session.execute(text(statement), values)
        return [dict(row._mapping) for row in result] if result.returns_rows else []


def scanning(target: Registration) -> Registration:
    target.settings = target.settings.model_copy(update={"malware_scanner": "clamd"})
    app.dependency_overrides[get_settings] = lambda: target.settings
    return target


async def work(
    target: Registration, scanner: ScriptedScanner | None = None, worker_id: str = "worker"
) -> RegistrationWorkerOutcome:
    worker = FileRegistrationWorker(
        session_factory=AsyncSessionFactory,
        staging=target.staging,
        storage=target.storage,
        settings=target.settings,
        worker_id=worker_id,
        scanner=scanner,
    )
    return (await worker.run_once()).outcome


async def upload(target: Registration, content: bytes = b"content", **data: str) -> Response:
    target.key = f"key-{uuid4()}"
    return await repeat_upload(target, content, **data)


async def repeat_upload(target: Registration, content: bytes = b"content", **data: str) -> Response:
    filename = data.pop("filename", "report.txt")
    return await target.client.post(
        f"/projects/{target.project_id}/files",
        files={"upload": (filename, content, "text/plain")},
        data=data,
        headers={"Idempotency-Key": target.key},
    )


@asynccontextmanager
async def signed_in(
    target: Registration, role: WorkspaceRole | None, *, operator: bool = False
) -> AsyncIterator[UUID]:
    """Use the real authorization for a real member, outsider (None) or platform operator."""

    async with AsyncSessionFactory() as session, session.begin():
        project = await session.get(Project, target.project_id)
        assert project is not None
        user = User(
            email=f"{uuid4()}@example.test",
            password_hash="unused",
            is_platform_operator=operator,
        )
        session.add(user)
        await session.flush()
        if role is not None:
            session.add(
                WorkspaceMembership(workspace_id=project.workspace_id, user_id=user.id, role=role)
            )
    before = app.dependency_overrides.copy()
    app.dependency_overrides.pop(require_project_writer, None)
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield user.id
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(before)


def cleanup(target: Registration, **overrides: int) -> RegistrationStorageCleanup:
    values = {
        "retry_seconds": 300,
        "abandoned_upload_seconds": 3600,
        "quarantine_retention_days": 30,
    } | overrides
    return RegistrationStorageCleanup(AsyncSessionFactory, target.staging, target.storage, **values)


async def open_intents(operation_id: UUID | str) -> set[str]:
    rows = await sql(
        "SELECT object_kind FROM storage_write_intents WHERE state <> 'purged' "
        "AND registration_operation_id = CAST(:id AS uuid)",
        id=str(operation_id),
    )
    return {str(row["object_kind"]) for row in rows}
