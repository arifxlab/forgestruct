from typing import Any, cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.authorization import (
    require_file_asset_activity_reader,
    require_file_asset_reader,
    require_file_asset_writer,
)
from backend.app.models.enums import FileAssetStatus, ProjectStatus, WorkspaceRole
from backend.app.models.user import User
from backend.app.services.catalog import list_project_files
from backend.app.services.project_search import search_project_content
from fastapi import HTTPException
from sqlalchemy.sql import Select


def _user() -> User:
    user_id = uuid4()
    return User(
        id=user_id,
        email=f"authorization-{user_id}@example.test",
        password_hash="test-password-hash",
    )


@pytest.mark.asyncio
async def test_catalog_query_filters_tombstoned_assets() -> None:
    session = AsyncMock()
    rows = Mock()
    rows.all.return_value = []
    session.scalars.return_value = rows

    await list_project_files(session, uuid4(), limit=10)

    statement = cast(Select[Any], session.scalars.await_args.args[0])
    sql = str(statement.compile())
    assert "file_assets.status !=" in sql


@pytest.mark.asyncio
async def test_search_query_only_includes_available_assets() -> None:
    session = AsyncMock()
    result = Mock()
    result.mappings.return_value.all.return_value = []
    session.execute.return_value = result

    await search_project_content(session, uuid4(), "needle", file_format="pdf")

    statement = cast(Select[Any], session.execute.await_args.args[0])
    sql = str(statement.compile())
    assert "file_assets.status =" in sql
    assert "file_assets.status !=" not in sql
    assert "processing_operations.status =" in sql


@pytest.mark.parametrize("query", ["", "   ", "x" * 257, "invalid\x00query"])
@pytest.mark.asyncio
async def test_search_rejects_empty_or_invalid_queries_before_database_work(query: str) -> None:
    session = AsyncMock()

    with pytest.raises(ValueError, match="1 to 256"):
        await search_project_content(session, uuid4(), query)

    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_search_does_not_advertise_a_page_past_the_maximum_offset() -> None:
    session = AsyncMock()
    result = Mock()
    result.mappings.return_value.all.return_value = [
        {
            "source_id": uuid4(),
            "file_id": uuid4(),
            "file_name": "result.pdf",
            "format": "pdf",
            "location": "Page 1",
            "excerpt": "needle",
            "score": 0.5,
            "extractor_version": None,
            "extracted_at": None,
        },
        {
            "source_id": uuid4(),
            "file_id": uuid4(),
            "file_name": "another-result.pdf",
            "format": "pdf",
            "location": "Page 2",
            "excerpt": "needle",
            "score": 0.4,
            "extractor_version": None,
            "extracted_at": None,
        },
    ]
    session.execute.return_value = result

    page = await search_project_content(session, uuid4(), "needle", limit=1, offset=5000)

    assert len(page.items) == 1
    assert page.has_more is False
    assert page.next_offset is None


@pytest.mark.asyncio
async def test_cross_project_writer_is_non_disclosing() -> None:
    user = _user()
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = None
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_writer(uuid4(), user, session)

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_viewer_cannot_delete_a_project_file() -> None:
    user = _user()
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.VIEWER,
        FileAssetStatus.AVAILABLE,
        ProjectStatus.ACTIVE,
    )
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_writer(uuid4(), user, session)

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_tombstoned_file_content_reader_is_non_disclosing() -> None:
    user = _user()
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.ADMIN,
        FileAssetStatus.DELETED,
        ProjectStatus.ACTIVE,
    )
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_reader(uuid4(), user, session)

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_tombstoned_file_activity_remains_available_to_project_readers() -> None:
    user = _user()
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.ADMIN,
        FileAssetStatus.DELETED,
        ProjectStatus.ACTIVE,
    )
    session.execute.return_value = result

    role = await require_file_asset_activity_reader(uuid4(), user, session)

    assert role == WorkspaceRole.ADMIN
