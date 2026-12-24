from __future__ import annotations

import base64
import hashlib
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.models.enums import (
    FileAssetStatus,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.project import Project
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.workspace import Workspace
from scripts import database_backup
from scripts.backup_set_s3 import S3BackupSetRepository
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


def _write_compose_volume_file(container_path: str, payload: bytes) -> None:
    encoded_payload = base64.b64encode(payload).decode("ascii")
    script = (
        "import base64,pathlib,sys; path=pathlib.Path(sys.argv[1]); "
        "path.parent.mkdir(parents=True,exist_ok=True); "
        "path.write_bytes(base64.b64decode(sys.argv[2]))"
    )
    database_backup._run(
        database_backup._compose(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "python",
            "api",
            "-c",
            script,
            container_path,
            encoded_payload,
        )
    )


@pytest.mark.asyncio
async def test_database_and_file_volumes_restore_as_one_backup_set(tmp_path: Path) -> None:
    if os.environ.get("FORGESTRUCT_BACKUP_SET_RESTORE_TEST") != "1":
        pytest.skip(
            "Set FORGESTRUCT_BACKUP_SET_RESTORE_TEST=1 for the dedicated Compose restore drill."
        )
    import boto3
    from botocore.config import Config

    settings = get_settings()
    payload = b"coordinated database and storage recovery drill"
    storage_key = str(uuid4())
    staging_key = str(uuid4())
    asset_id = uuid4()
    storage_sha256 = hashlib.sha256(payload).hexdigest()

    async with AsyncSessionFactory() as session:
        workspace = Workspace(name=f"Backup Drill Workspace {uuid4()}")
        project = Project(workspace=workspace, name=f"Backup Drill Project {uuid4()}")
        asset = FileAsset(
            id=asset_id,
            project=project,
            original_filename="backup-drill.txt",
            sha256=storage_sha256,
            size_bytes=len(payload),
            storage_backend="local",
            storage_key=storage_key,
            status=FileAssetStatus.AVAILABLE,
        )
        session.add_all((workspace, project, asset))
        await session.flush()
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                object_key=storage_key,
                file_asset_id=asset_id,
                size_bytes=len(payload),
                state=StorageWriteIntentState.PUBLISHED,
                published_at=datetime.now(UTC),
            )
        )
        session.add(
            StorageWriteIntent(
                backend="local",
                object_kind=StorageWriteIntentObjectKind.STAGING_READY,
                object_key=staging_key,
                size_bytes=len(b"staged recovery object"),
                is_orphan_cleanup=True,
                state=StorageWriteIntentState.PUBLISHED,
                published_at=datetime.now(UTC),
            )
        )
        await session.commit()

    _write_compose_volume_file(
        f"{database_backup.VOLUME_PATHS['storage']}/{storage_key}",
        payload,
    )
    _write_compose_volume_file(
        f"{database_backup.VOLUME_PATHS['staging']}/ready/{staging_key}",
        b"staged recovery object",
    )

    backup_set = tmp_path / "backup-set"
    database_backup.create_backup_set(backup_set)
    endpoint_url = os.environ.get("S3_BACKUP_ENDPOINT_URL")
    bucket = os.environ.get("S3_BACKUP_BUCKET")
    if not endpoint_url or not bucket:
        raise RuntimeError(
            "The dedicated restore drill requires its isolated S3-compatible endpoint."
        )

    s3_client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": "path"}),
    )
    s3_client.create_bucket(Bucket=bucket)
    set_id = f"drill-{uuid4().hex}"
    s3_repository = S3BackupSetRepository(
        bucket=bucket,
        prefix="ci/backup-restore",
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        endpoint_url=endpoint_url,
        client=s3_client,
    )
    assert s3_repository.publish(backup_set, set_id=set_id) == (
        f"s3://{bucket}/ci/backup-restore/{set_id}"
    )
    downloaded_backup_set = s3_repository.download(set_id, tmp_path / "off-host-download")
    target_database = f"forgestruct_restore_{uuid4().hex[:16]}"
    restored_root = tmp_path / "restored"
    database_backup.restore_backup_set(downloaded_backup_set, target_database, restored_root)

    database_url = make_url(settings.database_url.get_secret_value()).set(
        drivername="postgresql+asyncpg",
        database=target_database,
    )
    restore_engine = create_async_engine(database_url.render_as_string(hide_password=False))
    try:
        async with restore_engine.connect() as connection:
            restored_asset = (
                (
                    await connection.execute(
                        text(
                            "SELECT original_filename, storage_key, size_bytes, sha256, status "
                            "FROM file_assets WHERE id = :asset_id"
                        ),
                        {"asset_id": asset_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            restored_staging_intent = (
                (
                    await connection.execute(
                        text(
                            "SELECT object_key, state FROM storage_write_intents "
                            "WHERE object_kind = 'staging_ready' AND object_key = :staging_key"
                        ),
                        {"staging_key": staging_key},
                    )
                )
                .mappings()
                .one_or_none()
            )
    finally:
        await restore_engine.dispose()

    assert restored_asset is not None
    assert restored_asset["original_filename"] == "backup-drill.txt"
    assert restored_asset["storage_key"] == storage_key
    assert restored_asset["size_bytes"] == len(payload)
    assert restored_asset["sha256"] == storage_sha256
    assert restored_asset["status"] == "available"
    assert restored_staging_intent is not None
    assert restored_staging_intent["object_key"] == staging_key
    assert restored_staging_intent["state"] == "published"

    async with AsyncSessionFactory() as session:
        source_asset = await session.get(FileAsset, asset_id)
    assert source_asset is not None
    assert source_asset.sha256 == storage_sha256

    restored_object = restored_root / "storage" / storage_key
    assert restored_object.read_bytes() == payload
    assert hashlib.sha256(restored_object.read_bytes()).hexdigest() == restored_asset["sha256"]
    assert (
        restored_root / "staging" / "ready" / staging_key
    ).read_bytes() == b"staged recovery object"
    if os.name != "nt":
        assert stat.S_IMODE(restored_root.stat().st_mode) == 0o700
        assert stat.S_IMODE(restored_object.stat().st_mode) == 0o600
