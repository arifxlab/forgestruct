from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import URL, make_url

M11_HEAD = "a9f11c72e6d4"
M12_REVISIONS = (
    "a82d10f44c6e",
    "c7f5a1d9e204",
    "f4a2d8e617bc",
    "d7b1c9a4f263",
    "e9c2a3715f04",
    "f0b64a179c32",
)
STORAGE_QUOTA_REVISION = "b7e91f36c4ad"
EXPECTED_HEAD = STORAGE_QUOTA_REVISION
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

USER_IDS = (
    uuid.UUID("66666666-6666-4666-8666-666666666611"),
    uuid.UUID("66666666-6666-4666-8666-666666666612"),
)
MEMBERSHIP_IDS = (
    uuid.UUID("66666666-6666-4666-8666-666666666640"),
    uuid.UUID("66666666-6666-4666-8666-666666666641"),
)
WORKSPACE_ID = uuid.UUID("66666666-6666-4666-8666-666666666620")
PROJECT_ID = uuid.UUID("66666666-6666-4666-8666-666666666621")
BATCH_ID = uuid.UUID("66666666-6666-4666-8666-666666666622")
REGISTRATION_ID = uuid.UUID("66666666-6666-4666-8666-666666666623")
FILE_ID = uuid.UUID("66666666-6666-4666-8666-666666666601")
STORAGE_INTENT_ID = uuid.UUID("66666666-6666-4666-8666-666666666624")
PROCESSING_OPERATION_ID = uuid.UUID("66666666-6666-4666-8666-666666666625")
TOMBSTONE_FILE_ID = uuid.UUID("66666666-6666-4666-8666-666666666626")
TOMBSTONE_STORAGE_INTENT_ID = uuid.UUID("66666666-6666-4666-8666-666666666627")
TOMBSTONE_PURGE_OPERATION_ID = uuid.UUID("66666666-6666-4666-8666-666666666628")
UNKNOWN_ORPHAN_INTENT_ID = uuid.UUID("66666666-6666-4666-8666-666666666629")
RECONSTRUCTION_PROJECT_ID = uuid.UUID("66666666-6666-4666-8666-666666666630")
RECONSTRUCTION_JOB_ID = uuid.UUID("66666666-6666-4666-8666-666666666631")
REPORT_ID = uuid.UUID("66666666-6666-4666-8666-666666666632")
PLAN_ID = uuid.UUID("66666666-6666-4666-8666-666666666633")
SOURCE_ID = uuid.UUID("66666666-6666-4666-8666-666666666634")
FILE_SHA256 = "2b3a5e3b9937221ecb4a7f356a20dc9929432205dabe40273cb555e5d31f8dab"
REQUEST_FINGERPRINT = "a" * 64
MANIFEST_SHA256 = "b" * 64
REPORT_PAYLOAD = {"kind": "synthetic-migration-regression", "version": 1}
PLAN_PAYLOAD = {"steps": ["preserve-source", "verify-lineage"], "version": 1}

# The CI service container, and infrastructure/docker/docker-compose.test.yml.
DISPOSABLE_POSTGRES_PORTS = {5432, 53985}
PRESERVED_TABLES = (
    "users",
    "workspaces",
    "workspace_memberships",
    "projects",
    "ingestion_batches",
    "file_registration_operations",
    "file_assets",
    "storage_write_intents",
    "processing_operations",
)


def _migration_admin_url() -> URL:
    raw_url = os.environ.get("MIGRATION_TEST_ADMIN_URL")
    if not raw_url:
        pytest.fail("MIGRATION_TEST_ADMIN_URL must target the disposable CI PostgreSQL service.")

    try:
        url = make_url(raw_url)
    except Exception as error:
        pytest.fail(f"MIGRATION_TEST_ADMIN_URL is invalid: {error}")

    if (
        url.drivername != "postgresql+asyncpg"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or url.port not in DISPOSABLE_POSTGRES_PORTS
        or url.database != "postgres"
        or url.username != "forgestruct_test"
        or url.password != "forgestruct-ci-only"
        or url.query
    ):
        pytest.fail(
            "MIGRATION_TEST_ADMIN_URL must use the loopback PostgreSQL test service, "
            "database 'postgres', and role 'forgestruct_test'."
        )
    return url


def _connection_kwargs(url: URL, *, database: str | None = None) -> dict[str, object]:
    return {
        "host": url.host,
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "database": database or url.database,
    }


def _database_url(admin_url: URL, database: str) -> str:
    return admin_url.set(database=database).render_as_string(hide_password=False)


async def _create_database(admin_url: URL, database: str) -> None:
    connection = await asyncpg.connect(**_connection_kwargs(admin_url))
    try:
        await connection.execute(f'CREATE DATABASE "{database}"')
    finally:
        await connection.close()


async def _drop_database(admin_url: URL, database: str) -> None:
    connection = await asyncpg.connect(**_connection_kwargs(admin_url))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    finally:
        await connection.close()


def _run_alembic(database_url: str, *arguments: str) -> str:
    environment = os.environ.copy()
    environment.update(
        {
            "APP_ENV": "testing",
            "POSTGRES_USER": "forgestruct_test",
            "POSTGRES_PASSWORD": "forgestruct-ci-only",
            "DATABASE_URL": database_url,
            "REDIS_URL": "redis://127.0.0.1:6379/0",
            "CELERY_BROKER_URL": "redis://127.0.0.1:6379/1",
            "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6379/2",
            "SECRET_KEY": "ci-only-migration-regression-secret-0123456789",
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=180,
    )
    output = f"{result.stdout}{result.stderr}"
    safe_url = make_url(database_url).render_as_string(hide_password=True)
    output = output.replace(database_url, safe_url)
    assert result.returncode == 0, f"alembic {' '.join(arguments)} failed:\n{output}"
    return output


def _assert_alembic_revision(output: str, expected_revision: str) -> None:
    revisions = set(re.findall(r"(?<![A-Fa-f0-9])[A-Fa-f0-9]{12}(?![A-Fa-f0-9])", output))
    assert revisions == {expected_revision}, output


async def _table_counts(database_url: str) -> dict[str, int]:
    database_url_object = make_url(database_url)
    connection = await asyncpg.connect(**_connection_kwargs(database_url_object))
    try:
        return {
            table: await connection.fetchval(f'SELECT count(*) FROM "{table}"')
            for table in PRESERVED_TABLES
        }
    finally:
        await connection.close()


async def _seed_m11_data(database_url: str) -> dict[str, int]:
    database_url_object = make_url(database_url)
    connection = await asyncpg.connect(**_connection_kwargs(database_url_object))
    try:
        async with connection.transaction():
            await connection.executemany(
                "INSERT INTO users (id, email, password_hash, is_active, is_platform_operator) "
                "VALUES ($1, $2, $3, true, false)",
                [
                    (USER_IDS[0], "migration-owner@example.test", "synthetic-hash-owner"),
                    (USER_IDS[1], "migration-member@example.test", "synthetic-hash-member"),
                ],
            )
            await connection.execute(
                "INSERT INTO workspaces (id, name) VALUES ($1, $2)",
                WORKSPACE_ID,
                "Synthetic migration workspace",
            )
            await connection.executemany(
                "INSERT INTO workspace_memberships (id, workspace_id, user_id, role) "
                "VALUES ($1, $2, $3, $4)",
                [
                    (MEMBERSHIP_IDS[0], WORKSPACE_ID, USER_IDS[0], "owner"),
                    (MEMBERSHIP_IDS[1], WORKSPACE_ID, USER_IDS[1], "viewer"),
                ],
            )
            await connection.execute(
                "INSERT INTO projects (id, workspace_id, name, status) "
                "VALUES ($1, $2, $3, 'active')",
                PROJECT_ID,
                WORKSPACE_ID,
                "Synthetic migration project",
            )
            await connection.execute(
                "INSERT INTO ingestion_batches "
                "(id, project_id, source_type, status, completed_at) "
                "VALUES ($1, $2, 'single_file', 'completed', now())",
                BATCH_ID,
                PROJECT_ID,
            )
            await connection.execute(
                "INSERT INTO file_registration_operations "
                "(id, project_id, ingestion_batch_id, status, idempotency_key, "
                "request_fingerprint, staging_key, original_filename, original_extension, "
                "declared_media_type, size_bytes, sha256, storage_backend, storage_key, "
                "attempt_count, lease_generation) "
                "VALUES ($1, $2, $3, 'completed', $4, $5, $6, $7, '.pdf', "
                "'application/pdf', 4096, $8, 'local', $9, 1, 0)",
                REGISTRATION_ID,
                PROJECT_ID,
                BATCH_ID,
                "synthetic-migration-registration-v1",
                REQUEST_FINGERPRINT,
                "staging/synthetic-migration.pdf",
                "synthetic-migration.pdf",
                FILE_SHA256,
                "projects/synthetic-migration.pdf",
            )
            await connection.execute(
                "INSERT INTO file_assets "
                "(id, project_id, ingestion_batch_id, registration_operation_id, "
                "original_filename, original_extension, declared_media_type, size_bytes, "
                "sha256, storage_backend, storage_key, status) "
                "VALUES ($1, $2, $3, $4, 'synthetic-migration.pdf', '.pdf', "
                "'application/pdf', 4096, $5, 'local', $6, 'available')",
                FILE_ID,
                PROJECT_ID,
                BATCH_ID,
                REGISTRATION_ID,
                FILE_SHA256,
                "projects/synthetic-migration.pdf",
            )
            await connection.execute(
                "INSERT INTO storage_write_intents "
                "(id, backend, object_kind, object_key, file_asset_id, state, published_at) "
                "VALUES ($1, 'local', 'persistent_storage', $2, $3, 'published', now())",
                STORAGE_INTENT_ID,
                "projects/synthetic-migration.pdf",
                FILE_ID,
            )
            await connection.execute(
                "INSERT INTO processing_operations "
                "(id, file_asset_id, operation_type, status, attempt_count, lease_generation) "
                "VALUES ($1, $2, 'pdf_extraction', 'completed', 1, 0)",
                PROCESSING_OPERATION_ID,
                FILE_ID,
            )
    finally:
        await connection.close()

    return await _table_counts(database_url)


async def _seed_pre_lineage_reconstruction_records(database_url: str) -> None:
    database_url_object = make_url(database_url)
    connection = await asyncpg.connect(**_connection_kwargs(database_url_object))
    try:
        async with connection.transaction():
            await connection.execute(
                "INSERT INTO reconstruction_projects "
                "(id, project_id, created_by_user_id, display_name) VALUES ($1, $2, $3, $4)",
                RECONSTRUCTION_PROJECT_ID,
                PROJECT_ID,
                USER_IDS[0],
                "Synthetic lineage backfill",
            )
            await connection.execute(
                "INSERT INTO reconstruction_jobs "
                "(id, reconstruction_project_id, strategy, reconstruction_mode, status, "
                "outcome, source_count, manifest_sha256) "
                "VALUES ($1, $2, 'faithful', 'analysis_only', 'queued', NULL, 1, $3)",
                RECONSTRUCTION_JOB_ID,
                RECONSTRUCTION_PROJECT_ID,
                MANIFEST_SHA256,
            )
            await connection.execute(
                "INSERT INTO reconstruction_job_sources "
                "(id, reconstruction_job_id, file_asset_id, source_path, role, "
                "source_filename, source_sha256, source_size_bytes) "
                "VALUES ($1, $2, $3, 'src/app.ts', 'source', 'app.ts', $4, 4096)",
                SOURCE_ID,
                RECONSTRUCTION_JOB_ID,
                FILE_ID,
                FILE_SHA256,
            )
            await connection.execute(
                "INSERT INTO analysis_reports "
                "(id, reconstruction_job_id, revision, source_manifest_sha256, payload) "
                "VALUES ($1, $2, 1, $3, $4::json)",
                REPORT_ID,
                RECONSTRUCTION_JOB_ID,
                MANIFEST_SHA256,
                json.dumps(REPORT_PAYLOAD),
            )
            await connection.execute(
                "INSERT INTO reconstruction_plans "
                "(id, reconstruction_job_id, analysis_report_id, revision, "
                "source_manifest_sha256, payload) VALUES ($1, $2, $3, 1, $4, $5::json)",
                PLAN_ID,
                RECONSTRUCTION_JOB_ID,
                REPORT_ID,
                MANIFEST_SHA256,
                json.dumps(PLAN_PAYLOAD),
            )
    finally:
        await connection.close()


async def _seed_pre_quota_tombstone_intent(database_url: str) -> None:
    database_url_object = make_url(database_url)
    connection = await asyncpg.connect(**_connection_kwargs(database_url_object))
    try:
        async with connection.transaction():
            await connection.execute(
                "INSERT INTO file_assets "
                "(id, project_id, original_filename, original_extension, declared_media_type, "
                "size_bytes, sha256, storage_backend, storage_key, status) "
                "VALUES ($1, $2, 'deleted-migration.pdf', '.pdf', 'application/pdf', "
                "8192, $3, 'local', 'projects/deleted-migration.pdf', 'available')",
                TOMBSTONE_FILE_ID,
                PROJECT_ID,
                "c" * 64,
            )
            await connection.execute(
                "INSERT INTO processing_operations "
                "(id, file_asset_id, operation_type, operation_key, status, "
                "attempt_count, lease_generation) "
                "VALUES ($1, $2, 'file_purge', 'file-purge-v1', 'pending', 0, 0)",
                TOMBSTONE_PURGE_OPERATION_ID,
                TOMBSTONE_FILE_ID,
            )
            await connection.execute(
                "UPDATE file_assets SET status = 'deleted', deleted_at = now(), "
                "deletion_operation_id = $2, original_filename = NULL, "
                "original_extension = NULL, declared_media_type = NULL, size_bytes = 0, "
                "sha256 = NULL, storage_backend = NULL, storage_key = NULL "
                "WHERE id = $1",
                TOMBSTONE_FILE_ID,
                TOMBSTONE_PURGE_OPERATION_ID,
            )
            await connection.execute(
                "INSERT INTO storage_write_intents "
                "(id, backend, object_kind, object_key, file_asset_id, state) "
                "VALUES ($1, 'local', 'persistent_storage', "
                "'projects/deleted-migration.pdf', $2, 'purge_pending')",
                TOMBSTONE_STORAGE_INTENT_ID,
                TOMBSTONE_FILE_ID,
            )
            await connection.execute(
                "INSERT INTO storage_write_intents "
                "(id, backend, object_kind, object_key, is_orphan_cleanup, state) "
                "VALUES ($1, 'local', 'persistent_storage', $2, true, 'reserved')",
                UNKNOWN_ORPHAN_INTENT_ID,
                str(UNKNOWN_ORPHAN_INTENT_ID),
            )
    finally:
        await connection.close()


def _content_sha256(payload: dict[str, object]) -> str:
    envelope = {
        "payload_schema_version": 1,
        "canonicalization_version": 1,
        "payload": payload,
    }
    canonical = json.dumps(
        envelope,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8", errors="strict")
    return hashlib.sha256(canonical).hexdigest()


async def _assert_upgraded_data(database_url: str, expected_counts: dict[str, int]) -> None:
    database_url_object = make_url(database_url)
    connection = await asyncpg.connect(**_connection_kwargs(database_url_object))
    try:
        counts = await _table_counts(database_url)
        assert counts == expected_counts

        users = await connection.fetch(
            "SELECT id, email FROM users WHERE id = ANY($1::uuid[]) ORDER BY id",
            list(USER_IDS),
        )
        assert {row["id"] for row in users} == set(USER_IDS)
        assert {row["email"] for row in users} == {
            "migration-owner@example.test",
            "migration-member@example.test",
        }

        memberships = await connection.fetch(
            "SELECT id, workspace_id, user_id FROM workspace_memberships "
            "WHERE id = ANY($1::uuid[])",
            list(MEMBERSHIP_IDS),
        )
        assert {row["id"] for row in memberships} == set(MEMBERSHIP_IDS)
        assert all(row["workspace_id"] == WORKSPACE_ID for row in memberships)
        assert {row["user_id"] for row in memberships} == set(USER_IDS)

        project = await connection.fetchrow(
            "SELECT id, workspace_id, name, status FROM projects WHERE id = $1", PROJECT_ID
        )
        assert project is not None
        assert project["workspace_id"] == WORKSPACE_ID
        assert project["name"] == "Synthetic migration project"
        assert project["status"] == "active"

        batch = await connection.fetchrow(
            "SELECT id, project_id, source_type, status, completed_at "
            "FROM ingestion_batches WHERE id = $1",
            BATCH_ID,
        )
        assert batch is not None
        assert batch["project_id"] == PROJECT_ID
        assert batch["source_type"] == "single_file"
        assert batch["status"] == "completed"
        assert batch["completed_at"] is not None

        registration = await connection.fetchrow(
            "SELECT id, project_id, ingestion_batch_id, request_fingerprint, sha256, "
            "storage_key, status FROM file_registration_operations WHERE id = $1",
            REGISTRATION_ID,
        )
        assert registration is not None
        assert registration["project_id"] == PROJECT_ID
        assert registration["ingestion_batch_id"] == BATCH_ID
        assert registration["request_fingerprint"] == REQUEST_FINGERPRINT
        assert registration["sha256"] == FILE_SHA256
        assert registration["storage_key"] == "projects/synthetic-migration.pdf"
        assert registration["status"] == "completed"

        file_asset = await connection.fetchrow(
            "SELECT id, original_filename, sha256, size_bytes, storage_key, status, "
            "registration_operation_id FROM file_assets WHERE id = $1",
            FILE_ID,
        )
        assert file_asset is not None
        assert file_asset["id"] == FILE_ID
        assert file_asset["sha256"] == FILE_SHA256
        assert file_asset["original_filename"] == "synthetic-migration.pdf"
        assert file_asset["size_bytes"] == 4096
        assert file_asset["storage_key"] == "projects/synthetic-migration.pdf"
        assert file_asset["status"] == "available"
        assert file_asset["registration_operation_id"] == REGISTRATION_ID

        storage_intent = await connection.fetchrow(
            "SELECT file_asset_id, object_key, state, size_bytes "
            "FROM storage_write_intents WHERE id = $1",
            STORAGE_INTENT_ID,
        )
        assert storage_intent is not None
        assert storage_intent["file_asset_id"] == FILE_ID
        assert storage_intent["object_key"] == "projects/synthetic-migration.pdf"
        assert storage_intent["state"] == "published"
        assert storage_intent["size_bytes"] == 4096

        tombstone = await connection.fetchrow(
            "SELECT id, status, deleted_at, deletion_operation_id, size_bytes "
            "FROM file_assets WHERE id = $1",
            TOMBSTONE_FILE_ID,
        )
        assert tombstone is not None
        assert tombstone["status"] == "deleted"
        assert tombstone["deleted_at"] is not None
        assert tombstone["deletion_operation_id"] == TOMBSTONE_PURGE_OPERATION_ID
        assert tombstone["size_bytes"] == 0

        tombstone_intent = await connection.fetchrow(
            "SELECT file_asset_id, state, size_bytes FROM storage_write_intents WHERE id = $1",
            TOMBSTONE_STORAGE_INTENT_ID,
        )
        assert tombstone_intent is not None
        assert tombstone_intent["file_asset_id"] == TOMBSTONE_FILE_ID
        assert tombstone_intent["state"] == "purge_pending"
        assert tombstone_intent["size_bytes"] is None

        unknown_orphan_intent = await connection.fetchrow(
            "SELECT is_orphan_cleanup, state, size_bytes FROM storage_write_intents WHERE id = $1",
            UNKNOWN_ORPHAN_INTENT_ID,
        )
        assert unknown_orphan_intent is not None
        assert unknown_orphan_intent["is_orphan_cleanup"] is True
        assert unknown_orphan_intent["state"] == "reserved"
        assert unknown_orphan_intent["size_bytes"] is None

        processing_operations = await connection.fetch(
            "SELECT id, file_asset_id, project_id, reconstruction_job_id, "
            "operation_type, operation_key, status FROM processing_operations ORDER BY id"
        )
        assert len(processing_operations) == 3
        historical_operation = next(
            row for row in processing_operations if row["id"] == PROCESSING_OPERATION_ID
        )
        assert historical_operation["file_asset_id"] == FILE_ID
        assert historical_operation["project_id"] is None
        assert historical_operation["operation_type"] == "pdf_extraction"
        assert historical_operation["status"] == "completed"
        reconstruction_operation = next(
            row
            for row in processing_operations
            if row["operation_type"] == "reconstruction_analysis"
        )
        assert reconstruction_operation["file_asset_id"] is None
        assert reconstruction_operation["project_id"] == PROJECT_ID
        assert reconstruction_operation["reconstruction_job_id"] == RECONSTRUCTION_JOB_ID
        assert reconstruction_operation["operation_key"] == (
            f"reconstruction-analysis-v1:{RECONSTRUCTION_JOB_ID}"
        )
        assert reconstruction_operation["status"] == "pending"
        purge_operation = next(
            row for row in processing_operations if row["id"] == TOMBSTONE_PURGE_OPERATION_ID
        )
        assert purge_operation["file_asset_id"] == TOMBSTONE_FILE_ID
        assert purge_operation["operation_type"] == "file_purge"
        assert purge_operation["status"] == "pending"

        expected_report_sha256 = _content_sha256(REPORT_PAYLOAD)
        report = await connection.fetchrow(
            "SELECT revision, source_manifest_sha256, content_sha256, "
            "payload_schema_version, canonicalization_version "
            "FROM analysis_reports WHERE id = $1",
            REPORT_ID,
        )
        assert report is not None
        assert report["revision"] == 1
        assert report["source_manifest_sha256"] == MANIFEST_SHA256
        assert report["content_sha256"] == expected_report_sha256
        assert report["payload_schema_version"] == 1
        assert report["canonicalization_version"] == 1

        plan = await connection.fetchrow(
            "SELECT revision, source_manifest_sha256, analysis_report_id, "
            "analysis_report_revision, analysis_report_sha256, content_sha256, "
            "payload_schema_version, canonicalization_version, strategy "
            "FROM reconstruction_plans WHERE id = $1",
            PLAN_ID,
        )
        assert plan is not None
        assert plan["revision"] == 1
        assert plan["source_manifest_sha256"] == MANIFEST_SHA256
        assert plan["analysis_report_id"] == REPORT_ID
        assert plan["analysis_report_revision"] == 1
        assert plan["analysis_report_sha256"] == expected_report_sha256
        assert plan["content_sha256"] == _content_sha256(PLAN_PAYLOAD)
        assert plan["payload_schema_version"] == 1
        assert plan["canonicalization_version"] == 1
        assert plan["strategy"] == "faithful"

        foreign_keys = await connection.fetch(
            "SELECT constraint_row.conname, constraint_row.convalidated "
            "FROM pg_constraint AS constraint_row "
            "JOIN pg_namespace AS schema_row "
            "ON schema_row.oid = constraint_row.connamespace "
            "WHERE schema_row.nspname = 'public' AND constraint_row.contype = 'f'"
        )
        assert len(foreign_keys) == 86
        assert all(row["convalidated"] for row in foreign_keys)

        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await connection.execute(
                "INSERT INTO workspace_memberships (id, workspace_id, user_id, role) "
                "VALUES ($1, $2, $3, 'member')",
                uuid.uuid4(),
                WORKSPACE_ID,
                uuid.uuid4(),
            )
    finally:
        await connection.close()


def test_populated_m11_database_upgrades_through_m12_and_quota_accounting() -> None:
    admin_url = _migration_admin_url()
    database = f"forgestruct_m11_m12_{uuid.uuid4().hex}"
    database_url = _database_url(admin_url, database)
    database_created = False

    try:
        asyncio.run(_create_database(admin_url, database))
        database_created = True

        _run_alembic(database_url, "upgrade", M11_HEAD)
        _assert_alembic_revision(_run_alembic(database_url, "current"), M11_HEAD)

        pre_upgrade_counts = asyncio.run(_seed_m11_data(database_url))
        assert pre_upgrade_counts == {
            "users": 2,
            "workspaces": 1,
            "workspace_memberships": 2,
            "projects": 1,
            "ingestion_batches": 1,
            "file_registration_operations": 1,
            "file_assets": 1,
            "storage_write_intents": 1,
            "processing_operations": 1,
        }

        for revision in M12_REVISIONS:
            _run_alembic(database_url, "upgrade", revision)
            _assert_alembic_revision(_run_alembic(database_url, "current"), revision)
            if revision == M12_REVISIONS[0]:
                asyncio.run(_seed_pre_lineage_reconstruction_records(database_url))
        asyncio.run(_seed_pre_quota_tombstone_intent(database_url))
        _run_alembic(database_url, "upgrade", STORAGE_QUOTA_REVISION)
        _assert_alembic_revision(
            _run_alembic(database_url, "current"),
            STORAGE_QUOTA_REVISION,
        )
        _run_alembic(database_url, "upgrade", "head")

        _assert_alembic_revision(_run_alembic(database_url, "current"), EXPECTED_HEAD)
        _assert_alembic_revision(_run_alembic(database_url, "heads"), EXPECTED_HEAD)
        check_output = _run_alembic(database_url, "check")
        assert "No new upgrade operations detected" in check_output

        expected_counts = dict(pre_upgrade_counts)
        expected_counts["file_assets"] = 2
        expected_counts["storage_write_intents"] = 3
        expected_counts["processing_operations"] = 3
        asyncio.run(_assert_upgraded_data(database_url, expected_counts))
    finally:
        if database_created:
            asyncio.run(_drop_database(admin_url, database))
