from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from backend.app.core.authorization import (
    require_file_asset_activity_reader,
    require_file_asset_reader,
    require_file_asset_writer,
)
from backend.app.models.enums import FileAssetStatus, WorkspaceRole
from backend.app.services.catalog import list_project_files
from backend.app.services.project_search import search_project_content
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql


@pytest.mark.asyncio
async def test_catalog_query_filters_tombstoned_assets() -> None:
    session = AsyncMock()
    rows = Mock()
    rows.all.return_value = []
    session.scalars.return_value = rows

    await list_project_files(session, uuid4(), limit=10)

    statement = session.scalars.await_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "file_assets.status !=" in sql


@pytest.mark.asyncio
async def test_search_query_filters_tombstoned_assets() -> None:
    session = AsyncMock()
    result = Mock()
    result.mappings.return_value.all.return_value = []
    session.execute.return_value = result

    await search_project_content(session, uuid4(), "needle", file_format="pdf")

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "file_assets.status !=" in sql


@pytest.mark.asyncio
async def test_cross_project_writer_is_non_disclosing() -> None:
    user = SimpleNamespace(id=uuid4())
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = None
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_writer(uuid4(), user, session)

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_viewer_cannot_delete_a_project_file() -> None:
    user = SimpleNamespace(id=uuid4())
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.VIEWER,
        FileAssetStatus.AVAILABLE,
    )
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_writer(uuid4(), user, session)

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_tombstoned_file_content_reader_is_non_disclosing() -> None:
    user = SimpleNamespace(id=uuid4())
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.ADMIN,
        FileAssetStatus.DELETED,
    )
    session.execute.return_value = result

    with pytest.raises(HTTPException) as error:
        await require_file_asset_reader(uuid4(), user, session)

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_tombstoned_file_activity_remains_available_to_project_readers() -> None:
    user = SimpleNamespace(id=uuid4())
    session = AsyncMock()
    result = Mock()
    result.one_or_none.return_value = (
        uuid4(),
        uuid4(),
        WorkspaceRole.ADMIN,
        FileAssetStatus.DELETED,
    )
    session.execute.return_value = result

    role = await require_file_asset_activity_reader(uuid4(), user, session)

    assert role == WorkspaceRole.ADMIN
