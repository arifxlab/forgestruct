from collections.abc import AsyncGenerator, Generator
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import ProcessingOperationStatus, WorkspaceRole
from backend.app.services.file_deletion import FileDeletionIntentCoverageError
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def deletion_client(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, AsyncMock], None, None]:
    original_overrides = app.dependency_overrides.copy()

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        yield AsyncMock(spec=AsyncSession)

    operation = SimpleNamespace(
        id=uuid4(),
        status=ProcessingOperationStatus.PENDING,
        attempt_count=0,
    )
    delete_mock = AsyncMock(return_value=operation)
    monkeypatch.setattr(
        "backend.app.api.project_files.request_file_deletion",
        delete_mock,
    )
    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[require_file_asset_writer] = lambda: WorkspaceRole.ADMIN

    try:
        with TestClient(app) as client:
            yield client, delete_mock
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


def test_delete_file_returns_stable_accepted_operation(
    deletion_client: tuple[TestClient, AsyncMock],
) -> None:
    client, delete_mock = deletion_client
    file_asset_id = uuid4()

    first = client.delete(f"/files/{file_asset_id}")
    second = client.delete(f"/files/{file_asset_id}")

    assert first.status_code == 202
    assert second.status_code == 202
    assert (
        first.json()
        == second.json()
        == {
            "operation_id": str(delete_mock.return_value.id),
            "status": ProcessingOperationStatus.PENDING.value,
            "attempt_count": 0,
        }
    )
    assert delete_mock.await_count == 2
    assert all(call.args[1] == file_asset_id for call in delete_mock.await_args_list)


def test_delete_file_does_not_accept_missing_intent_coverage(
    deletion_client: tuple[TestClient, AsyncMock],
) -> None:
    client, delete_mock = deletion_client
    delete_mock.side_effect = FileDeletionIntentCoverageError("internal object details")

    response = client.delete(f"/files/{uuid4()}")

    assert response.status_code == 503
    assert "internal object details" not in response.text
