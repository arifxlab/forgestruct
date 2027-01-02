from __future__ import annotations

import copy
import hashlib
import json
import os
import traceback
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zipfile import ZipFile

import docker
import httpx
import pytest
from alembic import command
from alembic.config import Config
from backend.app.api import file_registration as file_registration_api
from backend.app.api import reconstruction as reconstruction_api
from backend.app.api.file_registration import get_staging_backend
from backend.app.core.auth import create_access_token, get_auth_db_session, hash_password
from backend.app.core.config import get_settings
from backend.app.db.session import get_db_session
from backend.app.main import app
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationType,
    ReconstructionMode,
    ReconstructionStage,
    ReconstructionStrategy,
    StorageWriteIntentObjectKind,
    StorageWriteIntentState,
    WorkspaceRole,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionRepairAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.models.storage_write_intent import StorageWriteIntent
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from backend.app.services import processing_operation_executor as processing_executor
from backend.app.services import reconstruction_validation
from backend.app.services.file_registration_worker import (
    FileRegistrationWorker,
    RegistrationWorkerOutcome,
)
from backend.app.services.processing_operation_executor import ProcessingExecutionOutcome
from backend.app.services.processing_operation_worker import ProcessingOperationWorker
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation import (
    MANIFEST_PATH,
    GenerationLineage,
    build_generated_project,
    verify_generated_project_archive,
)
from backend.app.services.reconstruction_packaging import (
    PACKAGE_MANIFEST_PATH,
    verify_output_package_archive,
)
from backend.app.services.reconstruction_repair import pages_to_frame
from backend.app.staging.local import LocalDurableStaging
from backend.app.storage.local import LocalStorageBackend
from backend.app.validation.archive import (
    ValidationArchiveError,
    build_validation_archive,
    stage_validation_archive,
)
from backend.app.validation.broker_api import _validate_profile_files, create_validation_broker_app
from backend.app.validation.client import ValidationBrokerClient
from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionStatus,
    ValidationInputFile,
    ValidationProfile,
)
from backend.app.validation.docker_runtime import DockerRuntime
from docker.errors import DockerException, ImageNotFound
from pydantic import SecretStr
from scripts.generated_preview_check import CASES_PATH, case_sources
from scripts.reconstruction_behavior_benchmark import case_files, generate_project
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool


class InspectingDockerRuntime(DockerRuntime):
    def __init__(self, settings: ValidationBrokerSettings, client: docker.DockerClient) -> None:
        super().__init__(settings, client=client)
        self.container_snapshots: list[dict[str, Any]] = []
        self.last_policy_snapshot: dict[str, Any] = {}
        self.preflight_errors: list[str] = []

    def preflight(self) -> None:
        try:
            super().preflight()
        except Exception as error:
            self.preflight_errors.append(f"{type(error).__name__}: {error}")
            raise

    def _assert_container_policy(
        self,
        container,
        volume,
        *,
        request,
        read_only_source: bool,
    ) -> None:
        container.reload()
        attrs = container.attrs
        config = attrs.get("Config", {})
        host = attrs.get("HostConfig", {})
        self.last_policy_snapshot = {
            "image": attrs.get("Image"),
            "user": config.get("User"),
            "privileged": host.get("Privileged"),
            "network": host.get("NetworkMode"),
            "readonly_root": host.get("ReadonlyRootfs"),
            "cap_drop": host.get("CapDrop"),
            "security_opt": host.get("SecurityOpt"),
            "memory": host.get("Memory"),
            "memory_swap": host.get("MemorySwap"),
            "nano_cpus": host.get("NanoCpus"),
            "pids": host.get("PidsLimit"),
            "binds": host.get("Binds"),
            "mounts": host.get("Mounts"),
            "actual_mounts": [
                {key: mount.get(key) for key in ("Type", "Name", "Destination", "RW")}
                for mount in attrs.get("Mounts", [])
            ],
            "tmpfs": host.get("Tmpfs"),
            "logs": host.get("LogConfig"),
            "environment_names": sorted(value.partition("=")[0] for value in config.get("Env", [])),
        }
        super()._assert_container_policy(
            container,
            volume,
            request=request,
            read_only_source=read_only_source,
        )
        self.container_snapshots.append(copy.deepcopy(container.attrs))


def _configured_runtime(tmp_path: Path) -> tuple[InspectingDockerRuntime, docker.DockerClient]:
    try:
        client = docker.from_env(timeout=10)
        image_reference = os.environ.get(
            "VALIDATION_EXECUTOR_IMAGE", "forgestruct-validation-executor:local"
        )
        image = client.images.get(image_reference)
    except (DockerException, ImageNotFound) as error:
        pytest.skip(f"Docker or the pinned validation image is unavailable: {type(error).__name__}")
    settings = ValidationBrokerSettings(
        _env_file=None,
        broker_token=SecretStr("I" * 43),
        executor_image=image.attrs["Id"],
        staging_directory=tmp_path,
    )
    return InspectingDockerRuntime(settings, client), client


async def _drop_test_schema(database_url: str, schema: str, engine: AsyncEngine) -> None:
    await engine.dispose()
    cleanup_engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with cleanup_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    finally:
        await cleanup_engine.dispose()


async def _create_test_schema(
    settings,
) -> tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]]:
    database_url = settings.database_url.get_secret_value()
    parsed_url = make_url(database_url)
    if (
        settings.app_env != "testing"
        or parsed_url.drivername != "postgresql+asyncpg"
        or "test" not in (parsed_url.username or "").casefold()
        or parsed_url.host not in {"127.0.0.1", "localhost", "::1"}
        or "test" not in (parsed_url.database or "").casefold()
    ):
        pytest.fail("The Docker-backed integration test requires a loopback testing database.")

    schema = f"test_m129_{uuid4().hex}"
    engine = create_async_engine(
        database_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

            def upgrade(sync_connection) -> None:
                config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
                config.attributes["connection"] = sync_connection
                command.upgrade(config, "head")

            await connection.run_sync(upgrade)
    except Exception:
        await _drop_test_schema(database_url, schema, engine)
        raise

    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return schema, engine, session_factory


def _prepare_request(
    root: Path,
    settings: ValidationBrokerSettings,
    *,
    profile: ValidationProfile,
    files: tuple[tuple[str, bytes], ...],
) -> tuple[ValidationExecutionRequest, Path]:
    root.mkdir()
    archive_path = root / "input.tar"
    request = build_validation_archive(
        archive_path,
        execution_id=uuid4(),
        profile=profile,
        source_manifest_sha256="b" * 64,
        files=files,
        limits=settings.limits,
    )
    source_root = root / "source"
    source_root.mkdir()
    stage_validation_archive(
        archive_path,
        source_root,
        execution_id=request.execution_id,
        profile=profile,
        source_manifest_sha256=request.source_manifest_sha256,
        input_sha256=request.input_sha256,
        limits=settings.limits,
    )
    return request, source_root


def _assert_resources_removed(client: docker.DockerClient, execution_id) -> None:
    filters = {"label": f"org.forgestruct.validation.execution-id={execution_id}"}
    assert client.containers.list(all=True, filters=filters) == []
    assert client.volumes.list(filters=filters) == []


def _generated_project_files() -> tuple[tuple[str, bytes], ...]:
    job_id = uuid4()
    parent_project_id = uuid4()
    report_id = uuid4()
    plan_id = uuid4()
    source_manifest_sha256 = "a" * 64
    report_payload: dict[str, object] = {
        "source_manifest_sha256": source_manifest_sha256,
        "findings": [],
        "limitations": [],
    }
    report_sha256 = canonical_artifact_sha256(report_payload)
    plan_payload: dict[str, object] = {
        "plan_id": "runtime-fixture-plan",
        "lineage": {
            "job_id": str(job_id),
            "source_manifest_sha256": source_manifest_sha256,
            "analysis_report_id": str(report_id),
            "analysis_report_revision": 2,
            "analysis_report_sha256": report_sha256,
            "strategy": "faithful",
        },
        "pages": [{"source_path": "index.html", "route_candidate": "/"}],
        "limitations": [],
        "unknowns": [],
    }
    lineage = GenerationLineage(
        job_id=job_id,
        parent_project_id=parent_project_id,
        source_manifest_sha256=source_manifest_sha256,
        report_id=report_id,
        report_revision=2,
        report_sha256=report_sha256,
        report_payload_schema_version=1,
        report_canonicalization_version=1,
        plan_id=plan_id,
        plan_revision=1,
        plan_sha256=canonical_artifact_sha256(plan_payload),
        plan_payload_schema_version=1,
        plan_canonicalization_version=1,
        strategy="faithful",
    )

    generated = build_generated_project(
        {"index.html": b"<main><h1>Runtime profile fixture</h1></main>"},
        lineage,
        report_payload,
        plan_payload,
    )
    return tuple(
        sorted(
            (path, content) for path, content in generated.files.items() if path != MANIFEST_PATH
        )
    )


def test_broker_allowlists_generated_profiles_without_weakening_legacy_profiles() -> None:
    files = tuple(
        ValidationInputFile(path=path, size_bytes=1, sha256="a" * 64)
        for path in (
            "package.json",
            "src/App.tsx",
            "public/source/package.json",
            "public/source/scripts/legacy.js",
            "public/assets/icon.svg",
        )
    )
    for profile in (
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    ):
        request = ValidationExecutionRequest(
            execution_id=uuid4(),
            profile=profile,
            files=files,
            input_sha256="b" * 64,
            source_manifest_sha256="c" * 64,
        )
        _validate_profile_files(request)

    legacy_request = ValidationExecutionRequest(
        execution_id=uuid4(),
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
        files=(files[1],),
        input_sha256="b" * 64,
        source_manifest_sha256="c" * 64,
    )
    with pytest.raises(ValidationArchiveError):
        _validate_profile_files(legacy_request)


def test_real_docker_runtime_enforces_isolation_and_runs_fixed_profiles(
    tmp_path: Path,
) -> None:
    runtime, client = _configured_runtime(tmp_path)
    try:
        runtime.preflight()
        cases = (
            (
                ValidationProfile.FRONTEND_MANIFEST,
                (("package.json", b'{"name":"sample","scripts":{"danger":"never-run"}}'),),
                ValidationExecutionStatus.SUCCEEDED,
                0,
            ),
            (
                ValidationProfile.JAVASCRIPT_SYNTAX,
                (("src/app.js", b"const ready = true;"),),
                ValidationExecutionStatus.SUCCEEDED,
                0,
            ),
            (
                ValidationProfile.TYPESCRIPT_SYNTAX,
                (("src/app.tsx", b"export const App = () => null;"),),
                ValidationExecutionStatus.SUCCEEDED,
                0,
            ),
            (
                ValidationProfile.JAVASCRIPT_SYNTAX,
                (("src/broken.js", b"const = ;"),),
                ValidationExecutionStatus.FAILED,
                1,
            ),
        )

        for index, (profile, files, status, exit_code) in enumerate(cases):
            request, source_root = _prepare_request(
                tmp_path / f"run-{index}",
                runtime.settings,
                profile=profile,
                files=files,
            )
            result = runtime.execute(request, source_root)
            assert result.status == status, (
                result.diagnostics[0],
                runtime.last_policy_snapshot.get("mounts"),
            )
            assert result.exit_code == exit_code
            assert result.cleanup_succeeded
            assert result.execution_id == request.execution_id
            _assert_resources_removed(client, request.execution_id)

        snapshots = runtime.container_snapshots
        assert len(snapshots) == len(cases) * 2
        for attrs in snapshots:
            config = attrs["Config"]
            host = attrs["HostConfig"]
            assert attrs["Image"] == runtime.settings.executor_image
            assert config["User"] == "10001:10001"
            assert host["Privileged"] is False
            assert host["NetworkMode"] == "none"
            assert host["ReadonlyRootfs"] is True
            assert "ALL" in host["CapDrop"]
            assert "no-new-privileges:true" in host["SecurityOpt"]
            assert host["Memory"] == runtime.settings.memory_limit_bytes
            assert host["MemorySwap"] == runtime.settings.memory_limit_bytes
            assert host["NanoCpus"] == int(runtime.settings.cpu_limit * 1_000_000_000)
            assert host["PidsLimit"] == runtime.settings.pids_limit
            assert host["Binds"] in (None, [])
            assert len(host["Mounts"]) == 1
            assert host["Mounts"][0]["Type"] == "volume"
            assert host["Mounts"][0]["Target"] == "/workspace"
            assert attrs["Mounts"][0]["Type"] == "volume"
            assert attrs["Mounts"][0]["Destination"] == "/workspace"
            assert attrs["Mounts"][0]["RW"] is (not host["Mounts"][0].get("ReadOnly", False))
            assert "/tmp" in host["Tmpfs"]
            assert host["LogConfig"]["Config"] == {"max-size": "64k", "max-file": "1"}
            assert not any(
                "SECRET" in env.upper() or "DATABASE" in env.upper() for env in config["Env"]
            )

        diagnostic_request, diagnostic_source = _prepare_request(
            tmp_path / "run-diagnostic",
            runtime.settings,
            profile=ValidationProfile.TYPESCRIPT_SYNTAX,
            files=(("src/broken.ts", b"const item: = 3;"),),
        )
        failed_result = runtime.execute(diagnostic_request, diagnostic_source)
        assert failed_result.status == ValidationExecutionStatus.FAILED
        assert failed_result.exit_code == 1
        assert failed_result.diagnostics
    finally:
        runtime.close()


def test_real_docker_runtime_validates_generated_react_project_profiles(tmp_path: Path) -> None:
    runtime, client = _configured_runtime(tmp_path)
    try:
        runtime.preflight()
        files = _generated_project_files()
        for profile in (
            ValidationProfile.GENERATED_PROJECT_SECURITY,
            ValidationProfile.GENERATED_PROJECT_TYPECHECK,
            ValidationProfile.GENERATED_PROJECT_BUILD,
        ):
            request, source_root = _prepare_request(
                tmp_path / profile.value,
                runtime.settings,
                profile=profile,
                files=files,
            )
            result = runtime.execute(request, source_root)
            assert result.status == ValidationExecutionStatus.SUCCEEDED, result.diagnostics
            assert result.exit_code == 0
            assert result.cleanup_succeeded
            assert result.profile_version == "generated-project-profile-v3"
            _assert_resources_removed(client, request.execution_id)

        untrusted_files = dict(files)
        source_manifest = json.loads(untrusted_files["package.json"])
        source_manifest["scripts"] = {
            "prebuild": "node -e 'process.exit(73)'",
            "build": "node -e 'process.exit(74)'",
            "postinstall": "node -e 'process.exit(75)'",
        }
        untrusted_files["package.json"] = json.dumps(source_manifest).encode()
        malicious_files = tuple(sorted(untrusted_files.items()))
        security_request, security_root = _prepare_request(
            tmp_path / "malicious-security",
            runtime.settings,
            profile=ValidationProfile.GENERATED_PROJECT_SECURITY,
            files=malicious_files,
        )
        security_result = runtime.execute(security_request, security_root)
        assert security_result.status == ValidationExecutionStatus.FAILED
        assert security_result.cleanup_succeeded
        _assert_resources_removed(client, security_request.execution_id)

        build_request, build_root = _prepare_request(
            tmp_path / "malicious-build",
            runtime.settings,
            profile=ValidationProfile.GENERATED_PROJECT_BUILD,
            files=malicious_files,
        )
        build_result = runtime.execute(build_request, build_root)
        assert build_result.status == ValidationExecutionStatus.SUCCEEDED, build_result.diagnostics
        assert build_result.exit_code == 0
        assert build_result.cleanup_succeeded
        _assert_resources_removed(client, build_request.execution_id)
    finally:
        runtime.close()


def test_real_docker_runtime_accepts_reconstructions_and_a_framed_repair(tmp_path: Path) -> None:
    """The fixed gates judge generator output as it is, and a repair from their real findings."""

    runtime, client = _configured_runtime(tmp_path / "runtime")
    corpora = Path(__file__).resolve().parents[1] / "fixtures" / "reconstruction"
    projects: dict[str, dict[str, bytes]] = {}
    for version in ("m12.9-v1", "m12.9-v2"):
        corpus_path = corpora / version / "corpus.json"
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        for case in corpus["cases"]:
            if case.get("split", corpus.get("split")) == "development":
                projects[case["case_id"]] = case_files(corpus_path, case)
    for case in json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]:
        projects[case["case_id"]] = case_sources(case)
    gates = (
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    )

    def run_gates(
        name: str, files: dict[str, bytes], selected: tuple[ValidationProfile, ...] = gates
    ) -> list[Any]:
        prepared = [
            _prepare_request(
                tmp_path / f"{name}-{gate.value}",
                runtime.settings,
                profile=gate,
                files=tuple(sorted(item for item in files.items() if item[0] != MANIFEST_PATH)),
            )
            for gate in selected
        ]
        with ThreadPoolExecutor(max_workers=runtime.settings.max_concurrent_executions) as pool:
            results = list(pool.map(lambda item: runtime.execute(*item), prepared))
        for request, _ in prepared:
            _assert_resources_removed(client, request.execution_id)
        return results

    try:
        runtime.preflight()
        modernization = ReconstructionStrategy.MODERNIZATION
        for index, (case_id, files) in enumerate(sorted(projects.items())):
            build = generate_project(case_id, files, modernization)
            for result in run_gates(f"case-{index}", dict(build.files)):
                assert result.status == ValidationExecutionStatus.SUCCEEDED, (
                    case_id,
                    result.profile,
                    result.diagnostics,
                )
                assert result.cleanup_succeeded

        broken = dict(projects["expense-tracker"])
        broken["src/main.tsx"] += b"\nexport const total: number = 'not a number';\n"
        failed = generate_project("broken", broken, ReconstructionStrategy.FAITHFUL)
        security, typecheck, _build = run_gates("broken", dict(failed.files))
        assert security.status == ValidationExecutionStatus.SUCCEEDED
        assert typecheck.status == ValidationExecutionStatus.FAILED
        framed = pages_to_frame(failed.manifest, typecheck.diagnostics)
        assert framed == {"index.html"}, typecheck.diagnostics
        repaired = generate_project(
            "broken", broken, ReconstructionStrategy.FAITHFUL, framed_pages=framed
        )
        for result in run_gates("repaired", dict(repaired.files)):
            assert result.status == ValidationExecutionStatus.SUCCEEDED, result.diagnostics

        # The gates also find these defects themselves, so a generator defect cannot pass them.
        sound = dict(
            generate_project(
                "sound", {"index.html": b"<h1>Sound</h1>"}, ReconstructionStrategy.FAITHFUL
            ).files
        )
        for name, path in {
            "shadowed-entry": "public/src/main.tsx",
            "shadowed-page": "public/index.html",
            "server-source": "public/checkout.php",
        }.items():
            security, _typecheck, _build = run_gates(name, {**sound, path: b"// source"})
            assert security.status == ValidationExecutionStatus.FAILED, name
            assert any(path in item for item in security.diagnostics), security.diagnostics
        config = sound["vite.config.ts"]
        assert config.count(b"= [];") == 1
        for index, (page_files, trusted) in enumerate(
            [
                (b'["lamp.html","guide/index.html"]', True),
                (b'["../lamp.html"]', False),
                (b'["/lamp.html"]', False),
                (b'["index.html"]', False),
                (b'["assets/index.js"]', False),
                (b'["lamp.html"].concat(process.env.HOME)', False),
            ]
        ):
            changed = config.replace(b"= [];", b"= " + page_files + b";")
            (security,) = run_gates(
                f"page-files-{index}", {**sound, "vite.config.ts": changed}, gates[:1]
            )
            assert (security.status == ValidationExecutionStatus.SUCCEEDED) is trusted, page_files
        changed = config.replace(b"= [];", b'= ["lamp.html"];')
        (security,) = run_gates(
            "hidden-page",
            {**sound, "vite.config.ts": changed, "public/lamp.html": b"<h1>Source</h1>"},
            gates[:1],
        )
        assert any("public/lamp.html" in item for item in security.diagnostics)
        shell = b'<!doctype html><html><body><div id="root"></div></body></html>'
        _security, _typecheck, build = run_gates("no-entry", {**sound, "index.html": shell})
        assert build.status == ValidationExecutionStatus.FAILED
        assert build.diagnostics
    finally:
        runtime.close()


def test_real_docker_runtime_isolates_concurrent_workspaces(tmp_path: Path) -> None:
    runtime, client = _configured_runtime(tmp_path)
    try:
        runtime.preflight()
        prepared = [
            _prepare_request(
                tmp_path / f"parallel-{index}",
                runtime.settings,
                profile=ValidationProfile.JAVASCRIPT_SYNTAX,
                files=((f"src/job-{index}.js", f"const job{index} = {index};".encode()),),
            )
            for index in range(2)
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda item: runtime.execute(*item), prepared))
        assert [result.status for result in results] == [
            ValidationExecutionStatus.SUCCEEDED,
            ValidationExecutionStatus.SUCCEEDED,
        ], [result.diagnostics for result in results]
        assert results[0].execution_id != results[1].execution_id
        volumes_by_execution: dict[str, set[str]] = {}
        for attrs in runtime.container_snapshots:
            execution_id = attrs["Config"]["Labels"]["org.forgestruct.validation.execution-id"]
            volume_name = attrs["HostConfig"]["Mounts"][0]["Source"]
            volumes_by_execution.setdefault(execution_id, set()).add(volume_name)
        assert len(volumes_by_execution) == 2
        assert all(len(volume_names) == 1 for volume_names in volumes_by_execution.values())
        assert len({next(iter(value)) for value in volumes_by_execution.values()}) == 2
        for request, _ in prepared:
            _assert_resources_removed(client, request.execution_id)
    finally:
        runtime.close()


@pytest.mark.asyncio
async def test_real_runtime_through_authenticated_broker_api(tmp_path: Path) -> None:
    runtime, client = _configured_runtime(tmp_path / "docker-runtime")
    try:
        app = create_validation_broker_app(runtime, runtime.settings)
        request, _ = _prepare_request(
            tmp_path / "worker-input",
            runtime.settings,
            profile=ValidationProfile.TYPESCRIPT_SYNTAX,
            files=(("src/app.ts", b"export const result: number = 42;"),),
        )
        broker_client = ValidationBrokerClient(
            base_url="http://validation-broker",
            token=runtime.settings.broker_token,
            timeout_seconds=90,
            max_request_bytes=runtime.settings.max_request_bytes,
            max_response_bytes=runtime.settings.max_output_bytes,
            transport_factory=lambda: httpx.ASGITransport(app=app),
        )
        result = await broker_client.execute(
            request,
            tmp_path / "worker-input" / "input.tar",
        )
        assert result.status == ValidationExecutionStatus.SUCCEEDED
        assert result.cleanup_succeeded
        _assert_resources_removed(client, request.execution_id)
    finally:
        runtime.close()


@pytest.mark.asyncio
async def test_standalone_html_upload_reconstruct_validate_and_download_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, _ = _configured_runtime(tmp_path / "docker-runtime")
    original_overrides = app.dependency_overrides.copy()
    schema: str | None = None
    quota_error_types: list[str] = []
    original_warning = file_registration_api.logger.warning

    def capture_quota_warning(message: str, *args: object, **kwargs: object) -> None:
        extra = kwargs.get("extra")
        if isinstance(extra, dict) and extra.get("event") == "storage_quota_rejected":
            quota_error_type = extra.get("quota_error_type")
            if isinstance(quota_error_type, str):
                quota_error_types.append(quota_error_type)
            return
        original_warning(message, *args, **kwargs)

    monkeypatch.setattr(file_registration_api.logger, "warning", capture_quota_warning)
    database_engine: AsyncEngine | None = None
    database_url: str | None = None
    try:
        runtime.preflight()
        settings = get_settings().model_copy(
            update={
                "storage_local_path": str(tmp_path / "storage"),
                "staging_local_path": str(tmp_path / "staging"),
                "max_upload_size_bytes": 1024 * 1024,
                "validation_broker_url": "http://validation-broker.test",
                "validation_broker_token": runtime.settings.broker_token,
            }
        )
        default_storage_total_quota_bytes = settings.storage_total_quota_bytes
        database_url = settings.database_url.get_secret_value()
        schema, database_engine, session_factory = await _create_test_schema(settings)
        staging = LocalDurableStaging(Path(settings.staging_local_path))
        storage = LocalStorageBackend(Path(settings.storage_local_path))
        broker_app = create_validation_broker_app(runtime, runtime.settings)
        broker_responses: list[tuple[str, int, str]] = []

        class RecordingASGITransport(httpx.ASGITransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                response = await super().handle_async_request(request)
                response_body = (await response.aread())[:2048].decode("utf-8", "replace")
                broker_responses.append((request.url.path, response.status_code, response_body))
                return response

        broker_client = ValidationBrokerClient(
            base_url=settings.validation_broker_url,
            token=runtime.settings.broker_token,
            timeout_seconds=settings.validation_broker_timeout_seconds,
            max_request_bytes=settings.validation_broker_max_request_bytes,
            max_response_bytes=settings.validation_max_response_bytes,
            transport_factory=lambda: RecordingASGITransport(app=broker_app),
        )
        monkeypatch.setattr(
            reconstruction_validation,
            "_create_client",
            lambda _settings: broker_client,
        )
        validation_errors: list[str] = []
        execute_validation = reconstruction_validation.execute_generated_project_validation

        async def capture_validation_error(*args, **kwargs):
            try:
                return await execute_validation(*args, **kwargs)
            except Exception as error:
                validation_errors.append(f"{type(error).__name__}: {error}")
                raise

        monkeypatch.setattr(
            reconstruction_validation,
            "execute_generated_project_validation",
            capture_validation_error,
        )
        validation_gate_errors: list[str] = []
        run_validation_gates = processing_executor.run_generated_project_validation_gates

        async def capture_validation_gate_error(*args, **kwargs):
            try:
                return await run_validation_gates(*args, **kwargs)
            except Exception as error:
                validation_gate_errors.append(f"{type(error).__name__}: {error}")
                raise

        monkeypatch.setattr(
            processing_executor,
            "run_generated_project_validation_gates",
            capture_validation_gate_error,
        )
        packaging_errors: list[str] = []
        create_package = processing_executor.create_reconstruction_output_package

        async def capture_packaging_error(*args, **kwargs):
            try:
                return await create_package(*args, **kwargs)
            except Exception as error:
                stack = "".join(traceback.format_tb(error.__traceback__)[-3:])
                packaging_errors.append(f"{type(error).__name__}: {error}\n{stack}")
                raise

        monkeypatch.setattr(
            processing_executor,
            "create_reconstruction_output_package",
            capture_packaging_error,
        )

        async def override_session() -> AsyncGenerator[AsyncSession, None]:
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = override_session
        app.dependency_overrides[get_auth_db_session] = override_session
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_staging_backend] = lambda: staging

        monkeypatch.setattr(reconstruction_api, "AsyncSessionFactory", session_factory)

        workspace = Workspace(name=f"M12.9 E2E Workspace {uuid4()}")
        user = User(
            email=f"m129-e2e-{uuid4()}@example.test",
            password_hash=hash_password("m12.9-test-account-password"),
        )
        project = Project(workspace=workspace, name=f"Standalone HTML {uuid4()}")
        membership = WorkspaceMembership(
            workspace=workspace,
            user=user,
            role=WorkspaceRole.OWNER,
        )
        async with session_factory() as session:
            session.add_all([project, membership])
            await session.commit()
        authorization = {"Authorization": f"Bearer {create_access_token(user.id, settings)}"}

        html_source = (
            b"<!doctype html><html><head><title>Quick Survey</title>"
            b"<style>body{font-family:sans-serif}</style></head><body><main>"
            b"<h1>Quick Survey</h1><form id='survey'><label>Name"
            b"<input name='name' required></label><button type='submit'>Save</button>"
            b"</form><p id='status'></p></main><script>"
            b"document.getElementById('survey').addEventListener('submit',event=>{"
            b"event.preventDefault();document.getElementById('status').textContent='Saved';});"
            b"</script></body></html>"
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=authorization,
        ) as client:
            upload_response = await client.post(
                f"/projects/{project.id}/files",
                files={"upload": ("index.html", html_source, "text/html")},
                headers={"Idempotency-Key": f"m12.9-standalone-{uuid4()}"},
            )
            assert upload_response.status_code == 202, upload_response.text
            registration_id = UUID(upload_response.json()["id"])

            registration_worker = FileRegistrationWorker(
                session_factory=session_factory,
                staging=staging,
                storage=storage,
                settings=settings,
                worker_id=f"m12.9-registration-{uuid4()}",
            )
            registration_result = await registration_worker.run_once()
            assert registration_result is not None
            assert registration_result.operation_id == registration_id
            assert registration_result.outcome == RegistrationWorkerOutcome.COMPLETED

            async with session_factory() as session:
                asset = await session.scalar(
                    select(FileAsset).where(FileAsset.registration_operation_id == registration_id)
                )
            assert asset is not None
            assert asset.status == FileAssetStatus.AVAILABLE

            reconstruction_project_response = await client.post(
                f"/projects/{project.id}/reconstruction-projects",
                json={"display_name": "M12.9 standalone HTML"},
            )
            assert reconstruction_project_response.status_code == 201
            reconstruction_project_id = reconstruction_project_response.json()["id"]
            job_response = await client.post(
                f"/projects/{project.id}/reconstruction-projects/{reconstruction_project_id}/jobs",
                json={
                    "strategy": ReconstructionStrategy.FAITHFUL.value,
                    "reconstruction_mode": ReconstructionMode.RECONSTRUCTION.value,
                    "sources": [
                        {
                            "file_asset_id": str(asset.id),
                            "source_path": "index.html",
                            "role": "primary",
                        }
                    ],
                },
            )
            assert job_response.status_code == 201, job_response.text
            job_id = job_response.json()["id"]

            processing_worker = ProcessingOperationWorker(
                session_factory=session_factory,
                settings=settings,
                worker_id=f"m12.9-processing-{uuid4()}",
            )
            processed_outcomes = []
            processed_operation_types = []
            for _ in range(16):
                result = await processing_worker.run_once()
                if result is None:
                    break
                async with session_factory() as session:
                    operation = await session.get(ProcessingOperation, result.operation_id)
                if result.outcome != ProcessingExecutionOutcome.COMPLETED:
                    async with session_factory() as session:
                        failed_validations = list(
                            (
                                await session.scalars(
                                    select(GeneratedProjectValidationResult).where(
                                        GeneratedProjectValidationResult.reconstruction_job_id
                                        == UUID(job_id)
                                    )
                                )
                            ).all()
                        )
                        packaging_checkpoint = await session.scalar(
                            select(ReconstructionStageCheckpoint).where(
                                ReconstructionStageCheckpoint.reconstruction_job_id == UUID(job_id),
                                ReconstructionStageCheckpoint.stage
                                == ReconstructionStage.PACKAGING,
                            )
                        )
                    validation_summary = [
                        (
                            validation.profile,
                            validation.status,
                            validation.exit_code,
                            validation.cleanup_succeeded,
                            validation.diagnostics,
                        )
                        for validation in failed_validations
                    ]
                    checkpoint_data = (
                        packaging_checkpoint.checkpoint_data
                        if packaging_checkpoint is not None
                        else None
                    )
                    checkpoint_status = (
                        packaging_checkpoint.status if packaging_checkpoint is not None else None
                    )
                    checkpoint_keys = (
                        sorted(checkpoint_data) if isinstance(checkpoint_data, dict) else None
                    )
                    broker_statuses = [(path, status) for path, status, _ in broker_responses]
                    pytest.fail(
                        "\n".join(
                            (
                                f"Processing operation: {result.outcome.value} "
                                f"{operation.operation_type} {operation.last_error_code}: "
                                f"{operation.last_error}",
                                f"Validation errors: {validation_errors}",
                                f"Validation gate errors: {validation_gate_errors}",
                                f"Packaging errors: {packaging_errors}",
                                "Packaging checkpoint: "
                                f"{checkpoint_status}, {type(checkpoint_data).__name__}, "
                                f"{checkpoint_keys}",
                                f"Broker responses: {broker_statuses}",
                                f"Runtime preflight errors: {runtime.preflight_errors}",
                                f"Validation results: {validation_summary}",
                            )
                        )
                    )
                processed_operation_types.append(operation.operation_type)
                processed_outcomes.append(result.outcome)
            else:
                pytest.fail(
                    "Reconstruction processing did not reach an idle state within 16 claims."
                )

            assert len(processed_outcomes) == 4
            assert set(processed_operation_types) == {
                ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value,
                ProcessingOperationType.RECONSTRUCTION_GENERATION.value,
                ProcessingOperationType.RECONSTRUCTION_VALIDATION.value,
                ProcessingOperationType.RECONSTRUCTION_PACKAGING.value,
            }
            completed_job_response = await client.get(
                f"/projects/{project.id}/reconstruction-projects/"
                f"{reconstruction_project_id}/jobs/{job_id}"
            )
            assert completed_job_response.status_code == 200
            completed_job = completed_job_response.json()
            assert completed_job["status"] == "succeeded"
            assert completed_job["outcome"] == "partial"
            assert {checkpoint["stage"] for checkpoint in completed_job["checkpoints"]} >= {
                "classification",
                "asset_dependency_analysis",
                "behavior_ui_analysis",
                "planning",
                "generation",
                "validation",
                "packaging",
            }

            analysis_response = await client.get(
                f"/projects/{project.id}/reconstruction-projects/"
                f"{reconstruction_project_id}/jobs/{job_id}/analysis"
            )
            assert analysis_response.status_code == 200
            analysis = analysis_response.json()
            assert analysis["report"] is not None
            assert analysis["plan"] is not None
            assert analysis["report"]["payload"]["behavior_ui"]["evidence"]
            assert (
                analysis["plan"]["payload"]["behavior_state"]["runtime_behavior_verified"] is False
            )

            async with session_factory() as session:
                validation_results = list(
                    (
                        await session.scalars(
                            select(GeneratedProjectValidationResult).where(
                                GeneratedProjectValidationResult.reconstruction_job_id
                                == UUID(job_id)
                            )
                        )
                    ).all()
                )
            assert {result.profile for result in validation_results} == {
                ValidationProfile.GENERATED_PROJECT_SECURITY.value,
                ValidationProfile.GENERATED_PROJECT_TYPECHECK.value,
                ValidationProfile.GENERATED_PROJECT_BUILD.value,
            }
            assert all(
                result.status == ValidationExecutionStatus.SUCCEEDED.value
                for result in validation_results
            )
            assert all(result.cleanup_succeeded for result in validation_results)

            base_path = (
                f"/projects/{project.id}/reconstruction-projects/"
                f"{reconstruction_project_id}/jobs/{job_id}"
            )
            revisions_response = await client.get(f"{base_path}/generated-revisions")
            assert revisions_response.status_code == 200
            revisions = revisions_response.json()
            assert len(revisions) == 1, "No repair was needed."
            revision = revisions[0]
            assert revision["outcome"] == "partial"
            assert revision["repair_attempt_number"] is None
            revision_response = await client.get(
                f"{base_path}/generated-revisions/{revision['id']}/archive"
            )
            assert revision_response.status_code == 200
            assert (
                hashlib.sha256(revision_response.content).hexdigest() == revision["archive_sha256"]
            )
            with ZipFile(BytesIO(revision_response.content)) as revision_archive:
                generated_manifest = json.loads(revision_archive.read(MANIFEST_PATH))
                # The generated route serves this page, so the original is not delivered next to it.
                assert html_source not in map(revision_archive.read, revision_archive.namelist())
            verify_generated_project_archive(revision_response.content, generated_manifest)
            assert [page["rendering"] for page in generated_manifest["pages"]] == ["react_markup"]
            assert (
                "SOURCE_SCRIPTS_RUN_UNMODIFIED_IN_RECONSTRUCTION"
                in (generated_manifest["limitations"])
            )

            packages_response = await client.get(f"{base_path}/output-packages")
            assert packages_response.status_code == 200
            packages = packages_response.json()
            assert len(packages) == 1
            package = packages[0]
            assert package["generated_project_revision_id"] == revision["id"]
            package_response = await client.get(
                f"{base_path}/output-packages/{package['id']}/archive"
            )
            assert package_response.status_code == 200
            assert hashlib.sha256(package_response.content).hexdigest() == package["package_sha256"]
            with ZipFile(BytesIO(package_response.content)) as package_archive:
                package_manifest = json.loads(package_archive.read(PACKAGE_MANIFEST_PATH))
            verify_output_package_archive(package_response.content, package_manifest)
            assert package_manifest["outcome"] == "partial"
            assert package_manifest["production_readiness_claim"] is False

            async with session_factory() as session:
                revision_record = await session.get(
                    GeneratedProjectRevision,
                    UUID(revision["id"]),
                )
                package_record = await session.get(OutputPackage, UUID(package["id"]))
                assert revision_record is not None
                assert package_record is not None
                archive_intent = await session.get(
                    StorageWriteIntent,
                    revision_record.archive_write_intent_id,
                )
                manifest_intent = await session.get(
                    StorageWriteIntent,
                    revision_record.manifest_write_intent_id,
                )
                package_intent = await session.get(
                    StorageWriteIntent,
                    package_record.package_write_intent_id,
                )
                assert archive_intent is not None
                assert manifest_intent is not None
                assert package_intent is not None
                assert archive_intent.size_bytes == revision_record.archive_size_bytes
                assert manifest_intent.size_bytes == revision_record.manifest_size_bytes
                assert package_intent.size_bytes == package_record.package_size_bytes

            async with session_factory() as session:
                active_storage_bytes = await session.scalar(
                    select(func.coalesce(func.sum(FileAsset.size_bytes), 0)).where(
                        FileAsset.project_id == project.id,
                        FileAsset.status != FileAssetStatus.DELETED,
                    )
                )
            settings.storage_total_quota_bytes = int(active_storage_bytes) + 1
            probe_quota_log_start = len(quota_error_types)
            probe_quota_response = await client.post(
                f"/projects/{project.id}/files",
                files={"upload": ("quota-probe.txt", b"x", "text/plain")},
                headers={"Idempotency-Key": f"m12.9-quota-probe-{uuid4()}"},
            )
            assert probe_quota_response.status_code == 507
            assert quota_error_types[probe_quota_log_start:] == ["GlobalStorageQuotaExceededError"]
            settings.storage_total_quota_bytes = default_storage_total_quota_bytes

            analysis_only_response = await client.post(
                f"/projects/{project.id}/reconstruction-projects/{reconstruction_project_id}/jobs",
                json={
                    "strategy": ReconstructionStrategy.FAITHFUL.value,
                    "reconstruction_mode": ReconstructionMode.ANALYSIS_ONLY.value,
                    "sources": [
                        {
                            "file_asset_id": str(asset.id),
                            "source_path": "index.html",
                            "role": "primary",
                        }
                    ],
                },
            )
            assert analysis_only_response.status_code == 201
            analysis_only_job_id = analysis_only_response.json()["id"]
            analysis_only_result = await processing_worker.run_once()
            assert analysis_only_result is not None
            assert analysis_only_result.outcome == ProcessingExecutionOutcome.COMPLETED
            async with session_factory() as session:
                analysis_only_operation = await session.get(
                    ProcessingOperation,
                    analysis_only_result.operation_id,
                )
                analysis_only_revisions = await session.scalar(
                    select(func.count())
                    .select_from(GeneratedProjectRevision)
                    .where(
                        GeneratedProjectRevision.reconstruction_job_id == UUID(analysis_only_job_id)
                    )
                )
                analysis_only_validations = await session.scalar(
                    select(func.count())
                    .select_from(GeneratedProjectValidationResult)
                    .where(
                        GeneratedProjectValidationResult.reconstruction_job_id
                        == UUID(analysis_only_job_id)
                    )
                )
                analysis_only_repairs = await session.scalar(
                    select(func.count())
                    .select_from(ReconstructionRepairAttempt)
                    .where(
                        ReconstructionRepairAttempt.reconstruction_job_id
                        == UUID(analysis_only_job_id)
                    )
                )
                analysis_only_packages = await session.scalar(
                    select(func.count())
                    .select_from(OutputPackage)
                    .where(OutputPackage.reconstruction_job_id == UUID(analysis_only_job_id))
                )
                analysis_only_operations = list(
                    (
                        await session.scalars(
                            select(ProcessingOperation).where(
                                ProcessingOperation.reconstruction_job_id
                                == UUID(analysis_only_job_id)
                            )
                        )
                    ).all()
                )
            assert analysis_only_operation is not None
            assert (
                analysis_only_operation.operation_type
                == ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value
            )
            assert analysis_only_revisions == 0
            assert analysis_only_validations == 0
            assert analysis_only_repairs == 0
            assert analysis_only_packages == 0
            assert len(analysis_only_operations) == 1
            assert analysis_only_operations[0].status.value == "completed"

            analysis_only_base_path = (
                f"/projects/{project.id}/reconstruction-projects/"
                f"{reconstruction_project_id}/jobs/{analysis_only_job_id}"
            )
            analysis_only_job_response = await client.get(analysis_only_base_path)
            assert analysis_only_job_response.status_code == 200
            analysis_only_job = analysis_only_job_response.json()
            assert analysis_only_job["status"] == "succeeded"
            assert analysis_only_job["outcome"] == "analysis_only"
            assert {checkpoint["stage"] for checkpoint in analysis_only_job["checkpoints"]} == {
                "classification",
                "asset_dependency_analysis",
                "behavior_ui_analysis",
                "planning",
            }
            analysis_only_report = await client.get(f"{analysis_only_base_path}/analysis")
            assert analysis_only_report.status_code == 200
            assert analysis_only_report.json()["report"] is not None
            assert analysis_only_report.json()["plan"] is not None
            assert (await client.get(f"{analysis_only_base_path}/generated-revisions")).json() == []
            assert (await client.get(f"{analysis_only_base_path}/output-packages")).json() == []

            corpus = json.loads(
                (
                    Path(__file__).resolve().parents[1]
                    / "fixtures"
                    / "reconstruction"
                    / "m12.9-v1"
                    / "corpus.json"
                ).read_text(encoding="utf-8")
            )
            multi_file_case = next(
                case
                for case in corpus["cases"]
                if case["case_id"] == "multi-page-navigation-local-assets-and-dynamic-menu"
            )
            multi_file_sources = []
            multi_file_contents = {}
            for source_path, content in multi_file_case["files"].items():
                content_bytes = content.encode("utf-8")
                extension = Path(source_path).suffix.casefold()
                content_type = {
                    ".css": "text/css",
                    ".html": "text/html",
                    ".js": "text/javascript",
                    ".svg": "image/svg+xml",
                    ".woff2": "font/woff2",
                }.get(extension, "application/octet-stream")
                quota_log_start = len(quota_error_types)
                upload_response = await client.post(
                    f"/projects/{project.id}/files",
                    files={"upload": (Path(source_path).name, content_bytes, content_type)},
                    headers={"Idempotency-Key": f"m12.9-multifile-{uuid4()}"},
                )
                unknown_intent_shapes: list[tuple[str, bool, bool, bool, bool, bool, bool]] = []
                if upload_response.status_code != 202:
                    async with session_factory() as session:
                        unknown_intent_rows = (
                            await session.execute(
                                select(
                                    StorageWriteIntent.state,
                                    StorageWriteIntent.is_orphan_cleanup,
                                    StorageWriteIntent.project_id,
                                    StorageWriteIntent.file_asset_id,
                                    StorageWriteIntent.registration_operation_id,
                                    StorageWriteIntent.transformation_id,
                                    StorageWriteIntent.reconstruction_job_id,
                                ).where(
                                    StorageWriteIntent.object_kind
                                    == StorageWriteIntentObjectKind.PERSISTENT_STORAGE,
                                    StorageWriteIntent.state != StorageWriteIntentState.PURGED,
                                    StorageWriteIntent.size_bytes.is_(None),
                                )
                            )
                        ).all()
                    unknown_intent_shapes = [
                        (
                            state.value,
                            is_orphan_cleanup,
                            project_id is not None,
                            file_asset_id is not None,
                            registration_operation_id is not None,
                            transformation_id is not None,
                            reconstruction_job_id is not None,
                        )
                        for (
                            state,
                            is_orphan_cleanup,
                            project_id,
                            file_asset_id,
                            registration_operation_id,
                            transformation_id,
                            reconstruction_job_id,
                        ) in unknown_intent_rows
                    ]
                assert upload_response.status_code == 202, (
                    f"{upload_response.text}; quota error types: "
                    f"{quota_error_types[quota_log_start:]}; "
                    f"unknown intent shapes: {unknown_intent_shapes}"
                )
                registration_id = UUID(upload_response.json()["id"])
                registration_result = await registration_worker.run_once()
                assert registration_result is not None
                assert registration_result.operation_id == registration_id
                assert registration_result.outcome == RegistrationWorkerOutcome.COMPLETED
                async with session_factory() as session:
                    source_asset = await session.scalar(
                        select(FileAsset).where(
                            FileAsset.registration_operation_id == registration_id
                        )
                    )
                assert source_asset is not None
                multi_file_contents[source_path] = content_bytes
                multi_file_sources.append(
                    {
                        "file_asset_id": str(source_asset.id),
                        "source_path": source_path,
                        "role": "primary" if source_path == "index.html" else "supporting",
                    }
                )

            multi_project_response = await client.post(
                f"/projects/{project.id}/reconstruction-projects",
                json={"display_name": "M12.9 multi-file source project"},
            )
            assert multi_project_response.status_code == 201
            multi_project_id = multi_project_response.json()["id"]
            multi_job_response = await client.post(
                f"/projects/{project.id}/reconstruction-projects/{multi_project_id}/jobs",
                json={
                    "strategy": ReconstructionStrategy.FAITHFUL.value,
                    "reconstruction_mode": ReconstructionMode.RECONSTRUCTION.value,
                    "sources": multi_file_sources,
                },
            )
            assert multi_job_response.status_code == 201, multi_job_response.text
            multi_job_id = multi_job_response.json()["id"]
            multi_operation_types = []
            for _ in range(16):
                result = await processing_worker.run_once()
                if result is None:
                    break
                async with session_factory() as session:
                    operation = await session.get(ProcessingOperation, result.operation_id)
                if result.outcome != ProcessingExecutionOutcome.COMPLETED:
                    pytest.fail(
                        f"Multi-file operation {operation.operation_type} failed: "
                        f"{operation.last_error_code}: {operation.last_error}"
                    )
                multi_operation_types.append(operation.operation_type)
            else:
                pytest.fail("Multi-file reconstruction did not reach idle within 16 claims.")
            assert set(multi_operation_types) == {
                ProcessingOperationType.RECONSTRUCTION_ANALYSIS.value,
                ProcessingOperationType.RECONSTRUCTION_GENERATION.value,
                ProcessingOperationType.RECONSTRUCTION_VALIDATION.value,
                ProcessingOperationType.RECONSTRUCTION_PACKAGING.value,
            }

            multi_base_path = (
                f"/projects/{project.id}/reconstruction-projects/"
                f"{multi_project_id}/jobs/{multi_job_id}"
            )
            multi_analysis_response = await client.get(f"{multi_base_path}/analysis")
            assert multi_analysis_response.status_code == 200
            multi_analysis = multi_analysis_response.json()
            assert multi_analysis["report"] is not None
            assert multi_analysis["plan"] is not None
            assert (
                multi_analysis["plan"]["payload"]["behavior_state"]["runtime_behavior_verified"]
                is False
            )
            resolved_targets = {
                item["target_path"]
                for item in multi_analysis["report"]["payload"]["references"]
                if item["status"] == "resolved" and item.get("target_path")
            }
            assert set(multi_file_case["resolved_reference_targets"]) <= resolved_targets
            evidence = multi_analysis["report"]["payload"]["behavior_ui"]["evidence"]
            assert all(item["provenance"]["source_sha256"] for item in evidence)

            multi_revisions = (await client.get(f"{multi_base_path}/generated-revisions")).json()
            assert len(multi_revisions) == 1
            multi_revision = multi_revisions[0]
            multi_archive_response = await client.get(
                f"{multi_base_path}/generated-revisions/{multi_revision['id']}/archive"
            )
            assert multi_archive_response.status_code == 200
            with ZipFile(BytesIO(multi_archive_response.content)) as multi_archive:
                multi_manifest = json.loads(multi_archive.read(MANIFEST_PATH))
                for source_path, content in multi_file_contents.items():
                    if source_path.endswith(".html"):
                        assert f"public/{source_path}" not in multi_archive.namelist()
                    else:
                        assert multi_archive.read(f"public/{source_path}") == content
            verify_generated_project_archive(multi_archive_response.content, multi_manifest)
            assert {page["rendering"] for page in multi_manifest["pages"]} == {"react_markup"}

            multi_packages = (await client.get(f"{multi_base_path}/output-packages")).json()
            assert len(multi_packages) == 1
            multi_package = multi_packages[0]
            multi_package_response = await client.get(
                f"{multi_base_path}/output-packages/{multi_package['id']}/archive"
            )
            assert multi_package_response.status_code == 200
            with ZipFile(BytesIO(multi_package_response.content)) as multi_package_archive:
                multi_package_manifest = json.loads(
                    multi_package_archive.read(PACKAGE_MANIFEST_PATH)
                )
            verify_output_package_archive(multi_package_response.content, multi_package_manifest)
            assert multi_package_manifest["production_readiness_claim"] is False

            unauthorized_user = User(
                email=f"m12.9-unauthorized-{uuid4()}@example.test",
                password_hash=hash_password("m12.9-isolated-test-account-password"),
            )
            async with session_factory() as session:
                session.add(unauthorized_user)
                await session.commit()
            unauthorized_headers = {
                "Authorization": f"Bearer {create_access_token(unauthorized_user.id, settings)}"
            }
            protected_paths = (
                f"/files/{asset.id}",
                multi_base_path,
                f"{multi_base_path}/analysis",
                f"{multi_base_path}/generated-revisions",
                f"{multi_base_path}/generated-revisions/{multi_revision['id']}/archive",
                f"{multi_base_path}/output-packages",
                f"{multi_base_path}/output-packages/{multi_package['id']}/archive",
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers=unauthorized_headers,
            ) as unauthorized_client:
                for protected_path in protected_paths:
                    response = await unauthorized_client.get(protected_path)
                    assert response.status_code in {403, 404}
                denied_write = await unauthorized_client.post(
                    f"/projects/{project.id}/reconstruction-projects",
                    json={"display_name": "Unauthorized project"},
                )
                assert denied_write.status_code in {403, 404}
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        runtime.close()
        if schema is not None and database_engine is not None and database_url is not None:
            await _drop_test_schema(database_url, schema, database_engine)
