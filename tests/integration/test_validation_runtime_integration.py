from __future__ import annotations

import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import docker
import httpx
import pytest
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation import (
    MANIFEST_PATH,
    GenerationLineage,
    build_generated_project,
)
from backend.app.validation.archive import build_validation_archive, stage_validation_archive
from backend.app.validation.broker_api import create_validation_broker_app
from backend.app.validation.client import ValidationBrokerClient
from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionStatus,
    ValidationProfile,
)
from backend.app.validation.docker_runtime import DockerRuntime
from docker.errors import DockerException, ImageNotFound
from pydantic import SecretStr


class InspectingDockerRuntime(DockerRuntime):
    def __init__(self, settings: ValidationBrokerSettings, client: docker.DockerClient) -> None:
        super().__init__(settings, client=client)
        self.container_snapshots: list[dict[str, Any]] = []
        self.last_policy_snapshot: dict[str, Any] = {}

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
            assert result.profile_version == "generated-project-profile-v1"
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
