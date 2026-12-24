"""Publish and retrieve verified backup sets from an S3-compatible bucket."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from importlib import import_module
from ipaddress import ip_address
from pathlib import Path
from typing import Any, TypedDict, cast
from urllib.parse import urlsplit
from uuid import uuid4

from scripts.database_backup import (
    BACKUP_MANIFEST_NAME,
    BACKUP_SET_FORMAT_VERSION,
    DATABASE_BACKUP_NAME,
    STAGING_ARCHIVE_NAME,
    STORAGE_ARCHIVE_NAME,
    _load_backup_set_manifest,
    _resolve_outside_source_checkout,
    verify_backup_set,
)

_S3_BUCKET_PATTERN = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]\Z")
_S3_SET_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_MAX_MANIFEST_BYTES = 1_048_576
_ARTIFACT_NAMES = (DATABASE_BACKUP_NAME, STORAGE_ARCHIVE_NAME, STAGING_ARCHIVE_NAME)


class BackupSetS3Error(RuntimeError):
    """Raised when S3-compatible backup publication or retrieval fails."""


class _FileMetadata(TypedDict):
    size_bytes: int
    sha256: str


class S3BackupSetRepository:
    """S3-compatible transport for immutable, manifest-committed backup sets."""

    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "forgestruct-backups",
        region_name: str | None = None,
        endpoint_url: str | None = None,
        server_side_encryption: str | None = None,
        kms_key_id: str | None = None,
        client: Any | None = None,
    ) -> None:
        if _S3_BUCKET_PATTERN.fullmatch(bucket) is None:
            raise ValueError("Backup bucket name is invalid.")
        normalized_prefix = prefix.strip("/")
        if (
            prefix.startswith("/")
            or "\\" in prefix
            or (
                normalized_prefix
                and any(part in {"", ".", ".."} for part in normalized_prefix.split("/"))
            )
        ):
            raise ValueError("Backup object prefix must be a safe relative path.")
        if server_side_encryption not in {None, "AES256", "aws:kms"}:
            raise ValueError("Server-side encryption must be AES256 or aws:kms.")
        if kms_key_id and server_side_encryption != "aws:kms":
            raise ValueError("A KMS key ID requires aws:kms server-side encryption.")
        if server_side_encryption == "aws:kms" and not kms_key_id:
            raise ValueError("aws:kms server-side encryption requires a KMS key ID.")
        if endpoint_url is not None:
            endpoint = urlsplit(endpoint_url)
            if (
                endpoint.scheme not in {"http", "https"}
                or endpoint.hostname is None
                or endpoint.username is not None
                or endpoint.password is not None
                or endpoint.query
                or endpoint.fragment
            ):
                raise ValueError(
                    "S3 endpoint URL must be an HTTP(S) URL without embedded credentials."
                )
            if endpoint.scheme == "http":
                try:
                    loopback = ip_address(endpoint.hostname).is_loopback
                except ValueError:
                    loopback = endpoint.hostname.lower() == "localhost"
                if not loopback:
                    raise ValueError(
                        "Plain HTTP S3 endpoints are permitted only on loopback hosts."
                    )

        if client is None:
            try:
                boto3 = import_module("boto3")
                botocore_config = import_module("botocore.config")
            except ImportError as error:
                raise BackupSetS3Error(
                    "Install the configured boto3 dependency to use S3 backup storage."
                ) from error
            client = cast(Any, boto3).client(
                "s3",
                region_name=region_name,
                endpoint_url=endpoint_url,
                config=cast(Any, botocore_config).Config(s3={"addressing_style": "path"}),
            )

        self.bucket = bucket
        self.prefix = normalized_prefix
        self._client = client
        self._server_side_encryption = server_side_encryption
        self._kms_key_id = kms_key_id

    def _set_prefix(self, set_id: str) -> str:
        if _S3_SET_ID_PATTERN.fullmatch(set_id) is None:
            raise ValueError("Backup set ID must be a safe single path segment.")
        return "/".join(part for part in (self.prefix, set_id) if part)

    def _object_key(self, set_prefix: str, filename: str) -> str:
        return f"{set_prefix}/{filename}"

    def _encryption_args(self) -> dict[str, str]:
        if self._server_side_encryption is None:
            return {}
        arguments = {"ServerSideEncryption": self._server_side_encryption}
        if self._kms_key_id is not None:
            arguments["SSEKMSKeyId"] = self._kms_key_id
        return arguments

    def _assert_prefix_unused(self, set_prefix: str) -> None:
        try:
            response = self._client.list_objects_v2(
                Bucket=self.bucket,
                Prefix=f"{set_prefix}/",
                MaxKeys=1,
            )
        except Exception as error:
            raise BackupSetS3Error(
                "Unable to inspect the configured backup bucket/prefix."
            ) from error
        if response.get("Contents"):
            raise FileExistsError("The off-host backup set prefix already contains objects.")

    def _verify_uploaded_object(self, key: str, *, size_bytes: int, sha256: str) -> None:
        try:
            response = self._client.head_object(Bucket=self.bucket, Key=key)
        except Exception as error:
            raise BackupSetS3Error("Unable to verify an uploaded backup object.") from error
        metadata = response.get("Metadata") or {}
        if response.get("ContentLength") != size_bytes or metadata.get("sha256") != sha256:
            raise BackupSetS3Error("Uploaded backup object metadata does not match its source.")
        if (
            self._server_side_encryption is not None
            and response.get("ServerSideEncryption") != self._server_side_encryption
        ):
            raise BackupSetS3Error(
                "Uploaded backup object lacks the requested server-side encryption."
            )
        if self._kms_key_id is not None and response.get("SSEKMSKeyId") != self._kms_key_id:
            raise BackupSetS3Error("Uploaded backup object does not use the requested KMS key.")

    def publish(self, backup_set: Path, *, set_id: str | None = None) -> str:
        backup_directory = Path(backup_set).expanduser().resolve()
        verify_backup_set(backup_directory)
        set_id = set_id or uuid4().hex
        set_prefix = self._set_prefix(set_id)
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except Exception as error:
            raise BackupSetS3Error(
                "Unable to access the configured off-host backup bucket."
            ) from error
        self._assert_prefix_unused(set_prefix)

        for filename in _ARTIFACT_NAMES:
            source = backup_directory / filename
            metadata = _file_metadata(source)
            upload_metadata = {
                "Metadata": {
                    "sha256": metadata["sha256"],
                    "size_bytes": str(metadata["size_bytes"]),
                },
                **self._encryption_args(),
            }
            try:
                self._client.upload_file(
                    str(source),
                    self.bucket,
                    self._object_key(set_prefix, filename),
                    ExtraArgs=upload_metadata,
                )
            except Exception as error:
                raise BackupSetS3Error(
                    "Off-host backup artifact upload failed; the set has no completion manifest."
                ) from error
            self._verify_uploaded_object(
                self._object_key(set_prefix, filename),
                size_bytes=metadata["size_bytes"],
                sha256=metadata["sha256"],
            )

        manifest_path = backup_directory / BACKUP_MANIFEST_NAME
        manifest_body = manifest_path.read_bytes()
        manifest_metadata = _file_metadata(manifest_path)
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=self._object_key(set_prefix, BACKUP_MANIFEST_NAME),
                Body=manifest_body,
                ContentType="application/json",
                Metadata={
                    "sha256": manifest_metadata["sha256"],
                    "size_bytes": str(manifest_metadata["size_bytes"]),
                    "format_version": str(BACKUP_SET_FORMAT_VERSION),
                },
                **self._encryption_args(),
            )
        except Exception as error:
            raise BackupSetS3Error(
                "Off-host manifest upload failed; the set has no completion marker."
            ) from error
        self._verify_uploaded_object(
            self._object_key(set_prefix, BACKUP_MANIFEST_NAME),
            size_bytes=manifest_metadata["size_bytes"],
            sha256=manifest_metadata["sha256"],
        )
        return f"s3://{self.bucket}/{set_prefix}"

    def download(self, set_id: str, output_directory: Path) -> Path:
        set_prefix = self._set_prefix(set_id)
        requested_output = Path(output_directory).expanduser()
        if requested_output.exists() or requested_output.is_symlink():
            raise FileExistsError(
                f"S3 backup download destination already exists: {requested_output}"
            )
        output = _resolve_outside_source_checkout(
            requested_output,
            "S3 backup download destination",
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.parent / f".{output.name}.{uuid4().hex}.partial"
        temporary.mkdir(mode=0o700)
        try:
            try:
                response = self._client.get_object(
                    Bucket=self.bucket,
                    Key=self._object_key(set_prefix, BACKUP_MANIFEST_NAME),
                )
                body = response["Body"]
                if response.get("ContentLength", 0) > _MAX_MANIFEST_BYTES:
                    body.close()
                    raise ValueError("S3 backup manifest exceeds the configured size limit.")
                manifest_body = body.read(_MAX_MANIFEST_BYTES + 1)
                body.close()
            except Exception as error:
                if isinstance(error, ValueError):
                    raise
                raise BackupSetS3Error("S3 backup completion manifest is unavailable.") from error
            if len(manifest_body) > _MAX_MANIFEST_BYTES:
                raise ValueError("S3 backup manifest exceeds the configured size limit.")
            manifest_path = temporary / BACKUP_MANIFEST_NAME
            with manifest_path.open("xb") as manifest_file:
                manifest_file.write(manifest_body)
            _load_backup_set_manifest(temporary)

            try:
                for filename in _ARTIFACT_NAMES:
                    self._client.download_file(
                        self.bucket,
                        self._object_key(set_prefix, filename),
                        str(temporary / filename),
                    )
            except Exception as error:
                raise BackupSetS3Error("Unable to download an off-host backup artifact.") from error
            verify_backup_set(temporary, verify_database=False)
            if output.exists() or output.is_symlink():
                raise FileExistsError(f"S3 backup download destination already exists: {output}")
            os.rename(temporary, output)
        except Exception:
            if temporary.is_dir() and not temporary.is_symlink():
                shutil.rmtree(temporary)
            raise
        return output


def _file_metadata(path: Path) -> _FileMetadata:
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"size_bytes": path.stat().st_size, "sha256": digest.hexdigest()}
