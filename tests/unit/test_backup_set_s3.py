from __future__ import annotations

import hashlib
import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from scripts import backup_set_s3, database_backup


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.upload_order: list[str] = []

    def head_bucket(self, *, Bucket: str) -> None:
        if Bucket != "forgestruct-backups":
            raise RuntimeError("unknown test bucket")

    def list_objects_v2(self, *, Bucket: str, Prefix: str, MaxKeys: int) -> dict[str, Any]:
        contents = [
            {"Key": key}
            for object_bucket, key in self.objects
            if object_bucket == Bucket and key.startswith(Prefix)
        ][:MaxKeys]
        return {"Contents": contents}

    def upload_file(
        self,
        filename: str,
        bucket: str,
        key: str,
        *,
        ExtraArgs: dict[str, Any],
    ) -> None:
        data = Path(filename).read_bytes()
        self.upload_order.append(key)
        self.objects[(bucket, key)] = {
            "Body": data,
            "ContentLength": len(data),
            "Metadata": ExtraArgs.get("Metadata", {}),
            "ServerSideEncryption": ExtraArgs.get("ServerSideEncryption"),
            "SSEKMSKeyId": ExtraArgs.get("SSEKMSKeyId"),
        }

    def put_object(self, **kwargs: Any) -> None:
        data = kwargs["Body"]
        bucket = kwargs["Bucket"]
        key = kwargs["Key"]
        self.upload_order.append(key)
        self.objects[(bucket, key)] = {
            "Body": data,
            "ContentLength": len(data),
            "Metadata": kwargs.get("Metadata", {}),
            "ServerSideEncryption": kwargs.get("ServerSideEncryption"),
            "SSEKMSKeyId": kwargs.get("SSEKMSKeyId"),
        }

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        item = self.objects[(Bucket, Key)]
        return {key: value for key, value in item.items() if key != "Body"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        item = self.objects[(Bucket, Key)]
        return {"ContentLength": item["ContentLength"], "Body": io.BytesIO(item["Body"])}

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        Path(filename).write_bytes(self.objects[(bucket, key)]["Body"])


def _write_tar(path: Path, name: str, payload: bytes) -> None:
    with tarfile.open(path, mode="w:gz") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))


def _create_local_backup_set(directory: Path) -> None:
    directory.mkdir()
    (directory / database_backup.DATABASE_BACKUP_NAME).write_bytes(b"database-dump")
    _write_tar(directory / database_backup.STORAGE_ARCHIVE_NAME, "storage-key", b"storage-object")
    _write_tar(
        directory / database_backup.STAGING_ARCHIVE_NAME,
        "ready/staging-key",
        b"staging-object",
    )
    artifacts = {}
    for kind, filename in (
        ("database", database_backup.DATABASE_BACKUP_NAME),
        ("storage", database_backup.STORAGE_ARCHIVE_NAME),
        ("staging", database_backup.STAGING_ARCHIVE_NAME),
    ):
        payload = (directory / filename).read_bytes()
        artifacts[kind] = {
            "filename": filename,
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    (directory / database_backup.BACKUP_MANIFEST_NAME).write_text(
        json.dumps(
            {
                "format_version": database_backup.BACKUP_SET_FORMAT_VERSION,
                "created_at": datetime.now(UTC).isoformat(),
                "consistency_protocol": "application_writers_stopped",
                "artifacts": artifacts,
            }
        ),
        encoding="utf-8",
    )


def _repository(client: FakeS3Client) -> backup_set_s3.S3BackupSetRepository:
    return backup_set_s3.S3BackupSetRepository(
        bucket="forgestruct-backups",
        prefix="ci/off-host",
        server_side_encryption="AES256",
        client=client,
    )


def test_s3_publish_uploads_artifacts_before_completion_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backup_set = tmp_path / "local-set"
    _create_local_backup_set(backup_set)
    monkeypatch.setattr(
        backup_set_s3,
        "verify_backup_set",
        lambda path: database_backup.verify_backup_set(path, verify_database=False),
    )
    client = FakeS3Client()
    repository = _repository(client)

    location = repository.publish(backup_set, set_id="set-001")

    assert location == "s3://forgestruct-backups/ci/off-host/set-001"
    assert client.upload_order[-1].endswith("/manifest.json")
    assert len(client.upload_order) == 4
    assert all(
        client.objects[("forgestruct-backups", key)]["ServerSideEncryption"] == "AES256"
        for key in client.upload_order
    )


def test_s3_download_verifies_manifest_and_all_artifact_checksums(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backup_set = tmp_path / "local-set"
    _create_local_backup_set(backup_set)
    monkeypatch.setattr(
        backup_set_s3,
        "verify_backup_set",
        lambda path, **kwargs: database_backup.verify_backup_set(path, verify_database=False),
    )
    client = FakeS3Client()
    repository = _repository(client)
    repository.publish(backup_set, set_id="set-002")
    downloaded = tmp_path / "downloaded-set"

    result = repository.download("set-002", downloaded)

    assert result == downloaded.resolve()
    assert (downloaded / database_backup.DATABASE_BACKUP_NAME).read_bytes() == b"database-dump"
    assert (
        database_backup.verify_backup_set(downloaded, verify_database=False)["format_version"] == 1
    )


def test_s3_publish_refuses_an_existing_set_prefix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backup_set = tmp_path / "local-set"
    _create_local_backup_set(backup_set)
    monkeypatch.setattr(
        backup_set_s3,
        "verify_backup_set",
        lambda path: database_backup.verify_backup_set(path, verify_database=False),
    )
    client = FakeS3Client()
    client.objects[("forgestruct-backups", "ci/off-host/set-003/partial-object")] = {
        "Body": b"partial",
        "ContentLength": 7,
        "Metadata": {},
    }

    with pytest.raises(FileExistsError):
        _repository(client).publish(backup_set, set_id="set-003")


def test_s3_repository_rejects_unsafe_bucket_prefix_and_encryption_options() -> None:
    client = FakeS3Client()
    with pytest.raises(ValueError, match="prefix"):
        backup_set_s3.S3BackupSetRepository(
            bucket="forgestruct-backups",
            prefix="../escape",
            client=client,
        )
    with pytest.raises(ValueError, match="KMS key"):
        backup_set_s3.S3BackupSetRepository(
            bucket="forgestruct-backups",
            server_side_encryption="aws:kms",
            client=client,
        )


def test_s3_custom_http_endpoint_is_limited_to_loopback() -> None:
    client = FakeS3Client()
    backup_set_s3.S3BackupSetRepository(
        bucket="forgestruct-backups",
        endpoint_url="http://127.0.0.1:19000",
        client=client,
    )

    with pytest.raises(ValueError, match="loopback"):
        backup_set_s3.S3BackupSetRepository(
            bucket="forgestruct-backups",
            endpoint_url="http://backup.example.test",
            client=client,
        )
    with pytest.raises(ValueError, match="embedded credentials"):
        backup_set_s3.S3BackupSetRepository(
            bucket="forgestruct-backups",
            endpoint_url="https://access:secret@backup.example.test",
            client=client,
        )
