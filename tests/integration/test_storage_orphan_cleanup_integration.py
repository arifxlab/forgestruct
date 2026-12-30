import hashlib
import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from backend.app.models.enums import (
    FileAssetStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from scripts.storage_write_intent_inventory import (
    _delete_orphan_intent,
    cleanup_orphan_intents,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


@pytest_asyncio.fixture
async def disposable_db_session() -> AsyncGenerator[AsyncSession, None]:
    database_url = os.environ.get("FORGESTRUCT_DISPOSABLE_DATABASE_URL")
    if not database_url:
        pytest.skip("Set FORGESTRUCT_DISPOSABLE_DATABASE_URL to an isolated disposable database.")

    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            outer_transaction = await connection.begin()
            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await outer_transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_orphan_cleanup_is_dry_run_and_protects_live_asset_references(
    disposable_db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = SimpleNamespace(
        storage_backend="local",
        storage_local_path=str(tmp_path / "storage"),
        staging_local_path=str(tmp_path / "staging"),
        storage_min_free_bytes=0,
        temporary_min_free_bytes=0,
    )
    Path(settings.storage_local_path).mkdir()
    storage_key = str(uuid4())
    live_key = str(uuid4())
    orphan_path = Path(settings.storage_local_path) / storage_key
    live_path = Path(settings.storage_local_path) / live_key
    orphan_path.write_bytes(b"orphan")
    live_content = b"still referenced"
    live_path.write_bytes(live_content)
    stale = datetime.now(UTC) - timedelta(days=2)

    workspace = Workspace(name=f"Orphan cleanup workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Orphan cleanup project {uuid4()}")
    live_asset = FileAsset(
        project=project,
        original_filename="live.bin",
        original_extension=".bin",
        declared_media_type="application/octet-stream",
        size_bytes=len(live_content),
        sha256=hashlib.sha256(live_content).hexdigest(),
        storage_backend="local",
        storage_key=live_key,
        status=FileAssetStatus.AVAILABLE,
    )
    orphan_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=storage_key,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=stale,
        published_at=stale,
        created_at=stale,
        updated_at=stale,
    )
    referenced_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=live_key,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=stale,
        published_at=stale,
        created_at=stale,
        updated_at=stale,
    )
    disposable_db_session.add_all(
        [workspace, project, live_asset, orphan_intent, referenced_intent]
    )
    await disposable_db_session.flush()

    session_factory = async_sessionmaker(
        bind=disposable_db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    dry_run = await cleanup_orphan_intents(
        session_factory,
        settings,
        dry_run=True,
        minimum_age=timedelta(days=1),
    )

    assert {candidate.object_key for candidate in dry_run.candidates} == {storage_key}
    assert dry_run.purged == ()
    assert orphan_path.exists()
    assert live_path.exists()

    applied = await cleanup_orphan_intents(
        session_factory,
        settings,
        dry_run=False,
        minimum_age=timedelta(days=1),
    )

    assert {candidate.object_key for candidate in applied.purged} == {storage_key}
    assert applied.skipped == applied.failed == ()
    assert not orphan_path.exists()
    assert live_path.exists()
    await disposable_db_session.refresh(orphan_intent)
    await disposable_db_session.refresh(referenced_intent)
    assert orphan_intent.state == StorageWriteIntentState.PURGED
    assert not orphan_intent.is_orphan_cleanup
    assert referenced_intent.state == StorageWriteIntentState.PUBLISHED


@pytest.mark.asyncio
async def test_orphan_cleanup_recovers_staging_deletion_after_database_finalize_failure(
    disposable_db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = SimpleNamespace(
        storage_backend="local",
        storage_local_path=str(tmp_path / "storage"),
        staging_local_path=str(tmp_path / "staging"),
        storage_min_free_bytes=0,
        temporary_min_free_bytes=0,
    )
    incoming_root = Path(settings.staging_local_path) / "incoming"
    ready_root = Path(settings.staging_local_path) / "ready"
    incoming_root.mkdir(parents=True)
    ready_root.mkdir(parents=True)
    incoming_key = str(uuid4())
    ready_key = str(uuid4())
    incoming_path = incoming_root / f"{incoming_key}.part"
    ready_path = ready_root / ready_key
    ready_path.write_bytes(b"abandoned ready upload")
    stale = datetime.now(UTC) - timedelta(days=2)

    interrupted_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.STAGING_INCOMING,
        object_key=incoming_key,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PURGE_PENDING,
        purge_started_at=stale,
        created_at=stale,
        updated_at=stale,
    )
    ready_intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.STAGING_READY,
        object_key=ready_key,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PUBLISHED,
        published_at=stale,
        created_at=stale,
        updated_at=stale,
    )
    disposable_db_session.add_all([interrupted_intent, ready_intent])
    await disposable_db_session.flush()

    session_factory = async_sessionmaker(
        bind=disposable_db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    result = await cleanup_orphan_intents(
        session_factory,
        settings,
        dry_run=False,
        minimum_age=timedelta(days=1),
    )

    assert {identity.object_key for identity in result.purged} == {incoming_key, ready_key}
    assert result.failed == result.skipped == ()
    assert not incoming_path.exists()
    assert not ready_path.exists()
    await disposable_db_session.refresh(interrupted_intent)
    await disposable_db_session.refresh(ready_intent)
    assert interrupted_intent.state == ready_intent.state == StorageWriteIntentState.PURGED

    repeated = await cleanup_orphan_intents(
        session_factory,
        settings,
        dry_run=False,
        minimum_age=timedelta(days=1),
    )
    assert repeated.candidates == repeated.purged == ()


@pytest.mark.asyncio
async def test_orphan_cleanup_rechecks_references_after_dry_run_planning(
    disposable_db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = SimpleNamespace(
        storage_backend="local",
        storage_local_path=str(tmp_path / "storage"),
        staging_local_path=str(tmp_path / "staging"),
        storage_min_free_bytes=0,
        temporary_min_free_bytes=0,
    )
    Path(settings.storage_local_path).mkdir()
    object_key = str(uuid4())
    content = b"reference created after dry-run planning"
    object_path = Path(settings.storage_local_path) / object_key
    object_path.write_bytes(content)
    stale = datetime.now(UTC) - timedelta(days=2)
    workspace = Workspace(name=f"Orphan recheck workspace {uuid4()}")
    project = Project(workspace=workspace, name=f"Orphan recheck project {uuid4()}")
    intent = StorageWriteIntent(
        backend="local",
        object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
        object_key=object_key,
        is_orphan_cleanup=True,
        state=StorageWriteIntentState.PUBLISHED,
        write_started_at=stale,
        published_at=stale,
        created_at=stale,
        updated_at=stale,
    )
    disposable_db_session.add_all([workspace, project, intent])
    await disposable_db_session.flush()
    session_factory = async_sessionmaker(
        bind=disposable_db_session.bind,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )
    dry_run = await cleanup_orphan_intents(
        session_factory,
        settings,
        dry_run=True,
        minimum_age=timedelta(days=1),
    )
    assert len(dry_run.candidates) == 1

    live_asset = FileAsset(
        project=project,
        original_filename="newly-referenced.bin",
        original_extension=".bin",
        declared_media_type="application/octet-stream",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_backend="local",
        storage_key=object_key,
        status=FileAssetStatus.AVAILABLE,
    )
    disposable_db_session.add(live_asset)
    await disposable_db_session.flush()

    deleted = await _delete_orphan_intent(
        session_factory,
        settings,
        dry_run.candidates[0],
        timedelta(days=1),
    )

    assert not deleted
    assert object_path.exists()
    await disposable_db_session.refresh(intent)
    assert intent.state == StorageWriteIntentState.PUBLISHED
    assert intent.is_orphan_cleanup
