from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import requests
from backend.app.validation.archive import build_validation_archive, stage_validation_archive
from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionStatus,
    ValidationProfile,
)
from backend.app.validation.docker_runtime import (
    DockerRuntime,
    DockerRuntimeUnavailableError,
)
from docker.errors import DockerException
from pydantic import SecretStr

_IMAGE_ID = f"sha256:{'a' * 64}"


def make_settings(tmp_path: Path, **overrides: Any) -> ValidationBrokerSettings:
    values: dict[str, Any] = {
        "_env_file": None,
        "broker_token": SecretStr("R" * 43),
        "executor_image": _IMAGE_ID,
        "staging_directory": tmp_path,
    }
    values.update(overrides)
    return ValidationBrokerSettings(**values)


def make_request(
    tmp_path: Path,
    *,
    profile: ValidationProfile = ValidationProfile.JAVASCRIPT_SYNTAX,
    path: str = "src/app.js",
    content: bytes = b"const app = true;",
) -> tuple[ValidationExecutionRequest, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    archive_path = tmp_path / f"{uuid4()}.tar"
    request = build_validation_archive(
        archive_path,
        execution_id=uuid4(),
        profile=profile,
        source_manifest_sha256="c" * 64,
        files=((path, content),),
        limits=ValidationBrokerSettings(
            _env_file=None,
            broker_token=SecretStr("R" * 43),
            executor_image=_IMAGE_ID,
            staging_directory=tmp_path,
        ).limits,
    )
    source_root = tmp_path / f"source-{uuid4()}"
    source_root.mkdir()
    stage_validation_archive(
        archive_path,
        source_root,
        execution_id=request.execution_id,
        profile=profile,
        source_manifest_sha256=request.source_manifest_sha256,
        input_sha256=request.input_sha256,
        limits=ValidationBrokerSettings(
            _env_file=None,
            broker_token=SecretStr("R" * 43),
            executor_image=_IMAGE_ID,
            staging_directory=tmp_path,
        ).limits,
    )
    return request, source_root


def valid_daemon_info() -> dict[str, Any]:
    return {
        "CgroupVersion": "2",
        "MemoryLimit": True,
        "SwapLimit": True,
        "PidsLimit": True,
        "SecurityOptions": ["name=seccomp,profile=builtin"],
        "ServerVersion": "test-daemon",
    }


def test_runtime_preflight_refuses_missing_daemon_controls(tmp_path: Path) -> None:
    runtime = DockerRuntime(make_settings(tmp_path))
    runtime._verify_daemon_info(valid_daemon_info())
    for key in ("MemoryLimit", "SwapLimit", "PidsLimit"):
        unsafe = valid_daemon_info()
        unsafe[key] = False
        with pytest.raises(DockerRuntimeUnavailableError, match="resource limits"):
            runtime._verify_daemon_info(unsafe)
    unsafe = valid_daemon_info()
    unsafe["SecurityOptions"] = []
    with pytest.raises(DockerRuntimeUnavailableError, match="seccomp"):
        runtime._verify_daemon_info(unsafe)
    unsafe = valid_daemon_info()
    unsafe["CgroupVersion"] = ""
    with pytest.raises(DockerRuntimeUnavailableError, match="cgroup"):
        runtime._verify_daemon_info(unsafe)


def test_runtime_preflight_rejects_untrusted_image_metadata(tmp_path: Path) -> None:
    runtime = DockerRuntime(make_settings(tmp_path))
    image = {
        "Id": _IMAGE_ID,
        "Config": {
            "User": "10001:10001",
            "Entrypoint": ["/usr/bin/timeout", "--signal=TERM"],
            "Env": ["PATH=/usr/bin", "DATABASE_URL=postgres://secret"],
        },
    }
    with pytest.raises(DockerRuntimeUnavailableError, match="unsafe environment"):
        runtime._verify_executor_image(image)
    image["Config"]["Env"] = ["PATH=/usr/bin"]
    runtime._verify_executor_image(image)
    image["Id"] = "sha256:" + "b" * 64
    with pytest.raises(DockerRuntimeUnavailableError, match="identity"):
        runtime._verify_executor_image(image)


class FakeVolume:
    def __init__(self, name: str, *, fail_cleanup: bool = False) -> None:
        self.name = name
        self.attrs = {"Driver": "local"}
        self.fail_cleanup = fail_cleanup
        self.removed = False

    def remove(self, *, force: bool) -> None:
        if self.fail_cleanup:
            raise DockerException("cleanup failed")
        self.removed = True


class FakeVolumeManager:
    def __init__(self, *, fail_cleanup: bool = False) -> None:
        self.volumes: list[FakeVolume] = []
        self.fail_cleanup = fail_cleanup

    def create(self, *, name: str, driver: str, labels: dict[str, str]) -> FakeVolume:
        assert driver == "local"
        assert labels["org.forgestruct.validation.managed"] == "true"
        volume = FakeVolume(name, fail_cleanup=self.fail_cleanup)
        self.volumes.append(volume)
        return volume


class FakeDockerClient:
    def __init__(self, *, fail_cleanup: bool = False) -> None:
        self.volumes = FakeVolumeManager(fail_cleanup=fail_cleanup)


class FakeContainer:
    def __init__(
        self,
        execution_id: UUID,
        resource: str,
        *,
        runtime: ControlledDockerRuntime,
    ) -> None:
        self.execution_id = execution_id
        self.resource = resource
        self.runtime = runtime
        self.attrs: dict[str, Any] = {}
        self.status = "created"
        self.removed = False

    def start(self) -> None:
        self.status = "running"

    def put_archive(self, path: str, data: bytes) -> bool:
        assert path == "/workspace"
        assert data
        return True

    def wait(self, *, timeout: int) -> dict[str, int]:
        if self.runtime.scenario == "timeout":
            raise requests.exceptions.Timeout()
        if self.runtime.scenario == "cancel":
            self.runtime.cancel(self.execution_id)
            return {"StatusCode": 137}
        return {"StatusCode": self.runtime.exit_code}

    def logs(self, *, stdout: bool, stderr: bool) -> bytes:
        if stdout:
            return json.dumps(
                {
                    "profile_version": "fixed-static-profile-v1",
                    "files_checked": 1,
                    "diagnostics": self.runtime.diagnostics,
                }
            ).encode()
        return b""

    def reload(self) -> None:
        return None

    def stop(self, *, timeout: int) -> None:
        self.status = "exited"

    def kill(self) -> None:
        self.status = "exited"

    def remove(self, *, force: bool, v: bool) -> None:
        self.removed = True
        self.status = "removed"


class ControlledDockerRuntime(DockerRuntime):
    def __init__(
        self,
        settings: ValidationBrokerSettings,
        *,
        scenario: str = "success",
        exit_code: int = 0,
        diagnostics: tuple[str, ...] = (),
        fail_cleanup: bool = False,
    ) -> None:
        self.fake_client = FakeDockerClient(fail_cleanup=fail_cleanup)
        super().__init__(settings, client=self.fake_client)
        self.scenario = scenario
        self.exit_code = exit_code
        self.diagnostics = diagnostics
        self.containers: list[FakeContainer] = []
        self.fail_cleanup = fail_cleanup

    def preflight(self) -> None:
        return None

    def _create_container(
        self,
        *,
        request: ValidationExecutionRequest,
        volume: FakeVolume,
        labels: dict[str, str],
        command: list[str],
        entrypoint: list[str] | None,
        read_only_source: bool,
    ) -> FakeContainer:
        container = FakeContainer(
            request.execution_id,
            labels["org.forgestruct.validation.resource"],
            runtime=self,
        )
        self.containers.append(container)
        return container

    def _assert_container_policy(
        self,
        container,
        volume,
        *,
        request: ValidationExecutionRequest,
        read_only_source: bool,
    ) -> None:
        return None

    def _pack_verified_source(
        self, source_root: Path, request: ValidationExecutionRequest
    ) -> bytes:
        return b"bounded-test-tar"

    def _remove_container(self, container: FakeContainer) -> bool:
        container.status = "exited"
        container.removed = True
        return not self.fail_cleanup


def test_runtime_lifecycle_preserves_nonzero_timeout_and_cancellation(tmp_path: Path) -> None:
    cases = (
        ("success", 0, ValidationExecutionStatus.SUCCEEDED, True),
        ("nonzero", 1, ValidationExecutionStatus.FAILED, True),
        ("timeout", 0, ValidationExecutionStatus.FAILED, True),
        ("cancel", 0, ValidationExecutionStatus.CANCELED, True),
        ("success", 0, ValidationExecutionStatus.FAILED, False),
    )
    for index, (scenario, exit_code, expected, clean) in enumerate(cases):
        settings = make_settings(tmp_path)
        runtime = ControlledDockerRuntime(
            settings,
            scenario=scenario,
            exit_code=exit_code,
            diagnostics=("syntax error",) if scenario == "nonzero" else (),
            fail_cleanup=not clean,
        )
        request, source_root = make_request(tmp_path / f"run-{index}")
        result = runtime.execute(request, source_root)
        assert result.status == expected
        assert result.cleanup_succeeded is clean
        if scenario == "nonzero":
            assert result.exit_code == 1
        if scenario == "timeout":
            assert "wall-clock" in result.diagnostics[0]
        if scenario == "cancel":
            assert "canceled" in result.diagnostics[0]
        assert all(container.removed for container in runtime.containers)
        assert runtime.fake_client.volumes.volumes[0].removed is clean


def test_runtime_rejects_profile_mismatch_without_creating_resources(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runtime = ControlledDockerRuntime(settings)
    request, source_root = make_request(
        tmp_path / "unsupported",
        profile=ValidationProfile.TYPESCRIPT_SYNTAX,
        path="src/app.js",
    )
    result = runtime.execute(request, source_root)
    assert result.status == ValidationExecutionStatus.FAILED
    assert runtime.fake_client.volumes.volumes == []


def test_runtime_records_cancel_requested_before_provisioning(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runtime = ControlledDockerRuntime(settings)
    request, source_root = make_request(tmp_path / "pre-canceled")
    assert runtime.cancel(request.execution_id)
    result = runtime.execute(request, source_root)
    assert result.status == ValidationExecutionStatus.CANCELED
    assert runtime.fake_client.volumes.volumes == []
