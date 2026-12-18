from __future__ import annotations

import hashlib
import io
import logging
import os
import stat
import tarfile
import threading
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

import docker
import requests
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.models.containers import Container
from docker.models.volumes import Volume
from docker.types import LogConfig, Mount
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationProfile,
)
from backend.app.validation.policy import normalize_validation_path, validate_input_files

logger = logging.getLogger(__name__)

_MANAGED_LABEL = "org.forgestruct.validation.managed"
_EXECUTION_LABEL = "org.forgestruct.validation.execution-id"
_RESOURCE_LABEL = "org.forgestruct.validation.resource"
_RUNTIME_VERSION = "docker-runtime-v1"
_PROFILE_VERSIONS = {
    ValidationProfile.FRONTEND_MANIFEST: "fixed-static-profile-v1",
    ValidationProfile.JAVASCRIPT_SYNTAX: "fixed-static-profile-v1",
    ValidationProfile.TYPESCRIPT_SYNTAX: "fixed-static-profile-v1",
    ValidationProfile.GENERATED_PROJECT_SECURITY: "generated-project-profile-v1",
    ValidationProfile.GENERATED_PROJECT_TYPECHECK: "generated-project-profile-v1",
    ValidationProfile.GENERATED_PROJECT_BUILD: "generated-project-profile-v1",
}
_MAX_DIAGNOSTICS = 80
_ALLOWED_EXECUTOR_ENVIRONMENT = frozenset(
    {
        "PATH",
        "NODE_VERSION",
        "YARN_VERSION",
        "NODE_PATH",
        "NODE_OPTIONS",
        "npm_config_update_notifier",
    }
)
_PROFILE_SUFFIXES = {
    ValidationProfile.FRONTEND_MANIFEST: frozenset({"package.json"}),
    ValidationProfile.JAVASCRIPT_SYNTAX: frozenset({".js", ".jsx", ".mjs"}),
    ValidationProfile.TYPESCRIPT_SYNTAX: frozenset({".ts", ".tsx"}),
}


class DockerRuntimeUnavailableError(RuntimeError):
    """The configured daemon or immutable validator image is unsafe or unavailable."""


class _ExecutorOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    profile_version: str = Field(min_length=1, max_length=64)
    files_checked: int = Field(gt=0, le=256)
    diagnostics: tuple[str, ...] = Field(max_length=_MAX_DIAGNOSTICS)


class _ActiveExecution:
    def __init__(self, container: Container) -> None:
        self.container = container
        self.cancel_requested = threading.Event()
        self.timed_out = threading.Event()


class DockerRuntime:
    """Provision fixed-profile one-shot containers using a daemon-managed volume."""

    def __init__(
        self,
        settings: ValidationBrokerSettings,
        *,
        client: docker.DockerClient | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._client_lock = threading.Lock()
        self._preflight_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._active: dict[UUID, _ActiveExecution] = {}
        self._pending_cancellations: OrderedDict[UUID, None] = OrderedDict()
        self._startup_swept = False
        self._concurrency = threading.BoundedSemaphore(settings.max_concurrent_executions)
        self._server_version = "unknown"

    def preflight(self) -> None:
        with self._preflight_lock:
            client = self._get_client()
            try:
                client.ping()
                info = client.info()
                self._verify_daemon_info(info)
                image = client.images.get(self.settings.executor_image)
                self._verify_executor_image(image.attrs)
                self._server_version = str(info.get("ServerVersion", "unknown"))[:64]
                if not self._startup_swept:
                    self._sweep_stale_resources(client)
                    self._startup_swept = True
            except DockerRuntimeUnavailableError:
                raise
            except (
                DockerException,
                APIError,
                ImageNotFound,
                KeyError,
                TypeError,
                ValueError,
            ) as error:
                raise DockerRuntimeUnavailableError(
                    "Docker runtime preflight failed closed."
                ) from error

    def execute(
        self,
        request: ValidationExecutionRequest,
        source_root: Path,
    ) -> ValidationExecutionResult:
        if request.profile not in _PROFILE_VERSIONS:
            return self._failed_result(request, "Validation profile is not executable.")
        if not self._concurrency.acquire(timeout=1.0):
            return self._failed_result(request, "Validation runtime capacity is unavailable.")
        try:
            return self._execute_bounded(request, source_root)
        finally:
            self._concurrency.release()

    def cancel(self, execution_id: UUID) -> bool:
        with self._state_lock:
            active = self._active.get(execution_id)
            if active is None:
                self._pending_cancellations[execution_id] = None
                if len(self._pending_cancellations) > 4096:
                    self._pending_cancellations.popitem(last=False)
                return True
            active.cancel_requested.set()
            container = active.container
        if not self._stop_container(container):
            raise DockerRuntimeUnavailableError("Active validation container could not be stopped.")
        return True

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _get_client(self) -> docker.DockerClient:
        with self._client_lock:
            if self._client is None:
                self._client = docker.DockerClient(
                    base_url=self.settings.docker_host,
                    version="auto",
                    timeout=self.settings.max_execution_seconds
                    + self.settings.cleanup_grace_seconds
                    + 15,
                )
            return self._client

    def _verify_daemon_info(self, info: dict[str, Any]) -> None:
        if str(info.get("CgroupVersion", "")) not in {"1", "2"}:
            raise DockerRuntimeUnavailableError(
                "Docker cgroup resource enforcement is unavailable."
            )
        for key in ("MemoryLimit", "SwapLimit", "PidsLimit"):
            if info.get(key) is not True:
                raise DockerRuntimeUnavailableError("Docker resource limits are unavailable.")
        security_options = info.get("SecurityOptions")
        if not isinstance(security_options, list) or not any(
            isinstance(option, str) and option.startswith("name=seccomp,profile=builtin")
            for option in security_options
        ):
            raise DockerRuntimeUnavailableError("Docker's default seccomp profile is unavailable.")

    def _verify_executor_image(self, attrs: dict[str, Any]) -> None:
        if attrs.get("Id") != self.settings.executor_image:
            raise DockerRuntimeUnavailableError("Pinned validation image identity does not match.")
        config = attrs.get("Config")
        if not isinstance(config, dict):
            raise DockerRuntimeUnavailableError("Pinned validation image metadata is malformed.")
        if config.get("User") != "10001:10001":
            raise DockerRuntimeUnavailableError("Validation image is not configured as non-root.")
        if config.get("Entrypoint") != ["/usr/bin/timeout", "--signal=TERM"]:
            raise DockerRuntimeUnavailableError("Validation image entrypoint is not allowlisted.")
        environment = config.get("Env") or []
        if not isinstance(environment, list) or any(
            not isinstance(value, str)
            or value.partition("=")[0] not in _ALLOWED_EXECUTOR_ENVIRONMENT
            for value in environment
        ):
            raise DockerRuntimeUnavailableError("Validation image contains an unsafe environment.")

    def _sweep_stale_resources(self, client: docker.DockerClient) -> None:
        for container in client.containers.list(
            all=True, filters={"label": f"{_MANAGED_LABEL}=true"}
        ):
            labels = container.labels
            if labels.get(_MANAGED_LABEL) == "true" and not self._remove_container(container):
                raise DockerRuntimeUnavailableError("Stale validation container cleanup failed.")
        for volume in client.volumes.list(filters={"label": f"{_MANAGED_LABEL}=true"}):
            if volume.attrs.get("Labels", {}).get(_MANAGED_LABEL) == "true":
                try:
                    volume.remove(force=True)
                except NotFound:
                    continue
                except DockerException as error:
                    raise DockerRuntimeUnavailableError(
                        "Stale validation volume cleanup failed."
                    ) from error

    def _execute_bounded(
        self,
        request: ValidationExecutionRequest,
        source_root: Path,
    ) -> ValidationExecutionResult:
        try:
            validated_files = validate_input_files(request.files, self.settings.limits)
            if validated_files != request.files or any(
                not _matches_profile(file.path, request.profile) for file in request.files
            ):
                raise ValueError("request does not match the fixed profile")
        except ValueError:
            return self._failed_result(request, "Validation request is outside the fixed policy.")

        with self._state_lock:
            if request.execution_id in self._pending_cancellations:
                self._pending_cancellations.pop(request.execution_id, None)
                return ValidationExecutionResult(
                    execution_id=request.execution_id,
                    profile=request.profile,
                    status=ValidationExecutionStatus.CANCELED,
                    exit_code=None,
                    input_sha256=request.input_sha256,
                    source_manifest_sha256=request.source_manifest_sha256,
                    profile_version=_PROFILE_VERSIONS[request.profile],
                    runtime_version=self._runtime_version,
                    diagnostics=("Validation canceled before runtime provisioning.",),
                    cleanup_succeeded=True,
                )

        try:
            self.preflight()
        except DockerRuntimeUnavailableError:
            return self._failed_result(request, "Validation runtime is unavailable.")

        client = self._get_client()
        labels = {
            _MANAGED_LABEL: "true",
            _EXECUTION_LABEL: str(request.execution_id),
        }
        volume: Volume | None = None
        stager: Container | None = None
        validator: Container | None = None
        active: _ActiveExecution | None = None
        timer: threading.Timer | None = None
        exit_code: int | None = None
        diagnostics: tuple[str, ...] = ()
        profile_version = _PROFILE_VERSIONS[request.profile]
        outcome = ValidationExecutionStatus.FAILED
        cleanup_succeeded = True
        phase = "workspace provisioning"

        try:
            volume = client.volumes.create(
                name=f"fs-validation-{request.execution_id.hex}",
                driver="local",
                labels={**labels, _RESOURCE_LABEL: "workspace"},
            )
            if volume.attrs.get("Driver") != "local":
                raise DockerRuntimeUnavailableError("Validation workspace volume driver is unsafe.")

            phase = "staging container provisioning"
            stager = self._create_container(
                request=request,
                volume=volume,
                labels={**labels, _RESOURCE_LABEL: "stager"},
                command=["120"],
                entrypoint=["/usr/bin/sleep"],
                read_only_source=False,
            )
            stager.start()
            phase = "staging container inspection"
            self._assert_container_policy(
                stager,
                volume,
                request=request,
                read_only_source=False,
            )
            phase = "bounded source transfer"
            staged = stager.put_archive(
                "/workspace", self._pack_verified_source(source_root, request)
            )
            if not staged:
                raise DockerRuntimeUnavailableError("Validation input transfer failed.")
            if not self._remove_container(stager):
                raise DockerRuntimeUnavailableError("Staging container cleanup failed.")
            stager = None

            phase = "validator container provisioning"
            validator = self._create_container(
                request=request,
                volume=volume,
                labels={**labels, _RESOURCE_LABEL: "validator"},
                command=[
                    f"--kill-after={self.settings.cleanup_grace_seconds}s",
                    f"{self.settings.max_execution_seconds}s",
                    "node",
                    "/opt/validator/runner.js",
                    request.profile.value,
                ],
                entrypoint=["/usr/bin/timeout", "--signal=TERM"],
                read_only_source=True,
            )
            validator.start()
            phase = "validator container inspection"
            self._assert_container_policy(
                validator,
                volume,
                request=request,
                read_only_source=True,
            )
            active = _ActiveExecution(validator)
            with self._state_lock:
                if request.execution_id in self._pending_cancellations:
                    self._pending_cancellations.pop(request.execution_id, None)
                    active.cancel_requested.set()
                self._active[request.execution_id] = active

            timer = threading.Timer(
                self.settings.max_execution_seconds,
                self._timeout_execution,
                args=(active,),
            )
            timer.daemon = True
            timer.start()
            phase = "fixed-profile execution"
            try:
                wait_result = validator.wait(
                    timeout=(
                        self.settings.max_execution_seconds
                        + self.settings.cleanup_grace_seconds
                        + 10
                    )
                )
                status_code = wait_result.get("StatusCode")
                if isinstance(status_code, int):
                    exit_code = status_code
                    if status_code == 124:
                        active.timed_out.set()
                else:
                    diagnostics = ("Validation runtime returned an invalid exit status.",)
            except requests.exceptions.Timeout:
                active.timed_out.set()
                self._stop_container(validator)
            finally:
                timer.cancel()
                timer = None

            if not active.timed_out.is_set() and not active.cancel_requested.is_set():
                phase = "bounded result collection"
                stdout_bytes = validator.logs(stdout=True, stderr=False) or b""
                stderr_bytes = validator.logs(stdout=False, stderr=True) or b""
                if (
                    len(stdout_bytes) + len(stderr_bytes) > self.settings.max_output_bytes
                    or stderr_bytes
                ):
                    diagnostics = ("Validation profile output was invalid or exceeded limits.",)
                else:
                    profile_version, diagnostics = self._parse_executor_output(
                        stdout_bytes, request
                    )
        except Exception as error:
            logger.warning(
                "Disposable validation execution failed",
                extra={
                    "execution_id": str(request.execution_id),
                    "failure_phase": phase,
                    "exception_type": type(error).__name__,
                },
            )
            if isinstance(error, DockerRuntimeUnavailableError):
                diagnostics = (f"Validation {phase} failed safely: {error}",)
            else:
                diagnostics = (f"Validation {phase} failed safely ({type(error).__name__}).",)
        finally:
            if timer is not None:
                timer.cancel()
            if validator is not None:
                cleanup_succeeded = self._remove_container(validator) and cleanup_succeeded
            if stager is not None:
                cleanup_succeeded = self._remove_container(stager) and cleanup_succeeded
            if volume is not None:
                try:
                    volume.remove(force=True)
                except NotFound:
                    pass
                except DockerException as error:
                    logger.error(
                        "Validation volume cleanup failed",
                        extra={
                            "execution_id": str(request.execution_id),
                            "exception_type": type(error).__name__,
                        },
                    )
                    cleanup_succeeded = False
            with self._state_lock:
                self._active.pop(request.execution_id, None)
                self._pending_cancellations.pop(request.execution_id, None)

        if active is not None and active.cancel_requested.is_set():
            outcome = ValidationExecutionStatus.CANCELED
            diagnostics = ("Validation execution was canceled.",)
        elif active is not None and active.timed_out.is_set():
            outcome = ValidationExecutionStatus.FAILED
            diagnostics = ("Validation execution exceeded its wall-clock limit.",)
        elif exit_code == 0 and not diagnostics and cleanup_succeeded:
            outcome = ValidationExecutionStatus.SUCCEEDED
        else:
            outcome = ValidationExecutionStatus.FAILED
            if not cleanup_succeeded:
                diagnostics = (*diagnostics, "Validation runtime cleanup failed.")
            elif not diagnostics:
                diagnostics = ("Validation profile returned a nonzero exit status.",)

        return ValidationExecutionResult(
            execution_id=request.execution_id,
            profile=request.profile,
            status=outcome,
            exit_code=exit_code,
            input_sha256=request.input_sha256,
            source_manifest_sha256=request.source_manifest_sha256,
            profile_version=profile_version,
            runtime_version=self._runtime_version,
            diagnostics=diagnostics[:_MAX_DIAGNOSTICS],
            cleanup_succeeded=cleanup_succeeded,
        )

    def _create_container(
        self,
        *,
        request: ValidationExecutionRequest,
        volume: Volume,
        labels: dict[str, str],
        command: list[str],
        entrypoint: list[str] | None,
        read_only_source: bool,
    ) -> Container:
        mounts = [
            Mount(
                target="/workspace",
                source=volume.name,
                type="volume",
                read_only=read_only_source,
            )
        ]
        return self._get_client().containers.create(
            image=self.settings.executor_image,
            name=f"fs-validation-{request.execution_id.hex}-{labels[_RESOURCE_LABEL]}",
            command=command,
            entrypoint=entrypoint,
            user="10001:10001",
            working_dir="/workspace",
            detach=True,
            stdin_open=False,
            tty=False,
            labels=labels,
            mounts=mounts,
            network_mode="none",
            read_only=True,
            privileged=False,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit=self.settings.memory_limit_bytes,
            memswap_limit=self.settings.memory_limit_bytes,
            nano_cpus=int(self.settings.cpu_limit * 1_000_000_000),
            pids_limit=self.settings.pids_limit,
            tmpfs={
                "/tmp": (
                    f"rw,noexec,nosuid,nodev,size={self.settings.scratch_limit_bytes},mode=1777"
                )
            },
            shm_size=16 * 1024 * 1024,
            log_config=LogConfig(
                type="json-file",
                config={"max-size": "64k", "max-file": "1"},
            ),
        )

    def _assert_container_policy(
        self,
        container: Container,
        volume: Volume,
        *,
        request: ValidationExecutionRequest,
        read_only_source: bool,
    ) -> None:
        container.reload()
        attrs = container.attrs
        config = attrs.get("Config", {})
        host_config = attrs.get("HostConfig", {})
        mounts = host_config.get("Mounts") or []
        environment = config.get("Env") or []
        actual_mounts = attrs.get("Mounts") or []
        checks = (
            (attrs.get("Image") == self.settings.executor_image, "fixed-image"),
            (config.get("User") == "10001:10001", "non-root-user"),
            (
                not any(
                    not isinstance(value, str)
                    or value.partition("=")[0] not in _ALLOWED_EXECUTOR_ENVIRONMENT
                    for value in environment
                ),
                "environment-allowlist",
            ),
            (host_config.get("Privileged") is False, "unprivileged"),
            (host_config.get("NetworkMode") == "none", "network-disabled"),
            (host_config.get("ReadonlyRootfs") is True, "read-only-root"),
            ("ALL" in (host_config.get("CapDrop") or []), "capabilities-dropped"),
            (
                "no-new-privileges:true" in (host_config.get("SecurityOpt") or []),
                "no-new-privileges",
            ),
            (host_config.get("Memory") == self.settings.memory_limit_bytes, "memory-limit"),
            (host_config.get("MemorySwap") == self.settings.memory_limit_bytes, "swap-limit"),
            (
                host_config.get("NanoCpus") == int(self.settings.cpu_limit * 1_000_000_000),
                "cpu-limit",
            ),
            (host_config.get("Binds") in (None, []), "no-bind-mounts"),
            (
                config.get("Entrypoint")
                == (
                    ["/usr/bin/sleep"]
                    if not read_only_source
                    else ["/usr/bin/timeout", "--signal=TERM"]
                ),
                "fixed-entrypoint",
            ),
            (
                config.get("Cmd")
                == (
                    ["120"]
                    if not read_only_source
                    else [
                        f"--kill-after={self.settings.cleanup_grace_seconds}s",
                        f"{self.settings.max_execution_seconds}s",
                        "node",
                        "/opt/validator/runner.js",
                        request.profile.value,
                    ]
                ),
                "fixed-command",
            ),
            (len(mounts) == 1, "host-volume-count"),
            (len(mounts) == 1 and mounts[0].get("Type") == "volume", "host-volume-type"),
            (len(mounts) == 1 and mounts[0].get("Source") == volume.name, "host-volume-source"),
            (len(mounts) == 1 and mounts[0].get("Target") == "/workspace", "host-volume-target"),
            (
                len(mounts) == 1 and mounts[0].get("ReadOnly", False) is read_only_source,
                "host-volume-readonly",
            ),
            (len(actual_mounts) == 1, "actual-volume-count"),
            (
                len(actual_mounts) == 1 and actual_mounts[0].get("Type") == "volume",
                "actual-volume-type",
            ),
            (
                len(actual_mounts) == 1 and actual_mounts[0].get("Name") == volume.name,
                "actual-volume-name",
            ),
            (
                len(actual_mounts) == 1 and actual_mounts[0].get("Destination") == "/workspace",
                "actual-volume-target",
            ),
            (
                len(actual_mounts) == 1 and actual_mounts[0].get("RW") is (not read_only_source),
                "actual-volume-readonly",
            ),
            (self._tmpfs_is_bounded(host_config.get("Tmpfs")), "scratch-limit"),
            (self._log_config_is_bounded(host_config.get("LogConfig")), "log-limit"),
        )
        failed_checks = [name for passed, name in checks if not passed]
        if failed_checks:
            raise DockerRuntimeUnavailableError(
                "Effective disposable-container policy failed: " + ", ".join(failed_checks)
            )

    def _tmpfs_is_bounded(self, value: Any) -> bool:
        expected = f"rw,noexec,nosuid,nodev,size={self.settings.scratch_limit_bytes},mode=1777"
        return isinstance(value, dict) and value.get("/tmp") == expected

    @staticmethod
    def _log_config_is_bounded(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and value.get("Type") == "json-file"
            and value.get("Config") == {"max-size": "64k", "max-file": "1"}
        )

    def _pack_verified_source(
        self,
        source_root: Path,
        request: ValidationExecutionRequest,
    ) -> bytes:
        output = io.BytesIO()
        total_bytes = 0
        try:
            if not stat.S_ISDIR(source_root.lstat().st_mode):
                raise DockerRuntimeUnavailableError("Validation source root is unsafe.")
        except OSError as error:
            raise DockerRuntimeUnavailableError("Validation source root is unavailable.") from error

        with tarfile.open(fileobj=output, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for source_file in request.files:
                safe_path = normalize_validation_path(source_file.path)
                parts = PurePosixPath(safe_path).parts
                source_path = source_root
                for part in parts[:-1]:
                    source_path = source_path / part
                    try:
                        if not stat.S_ISDIR(source_path.lstat().st_mode):
                            raise DockerRuntimeUnavailableError(
                                "Verified validation path contains a non-directory entry."
                            )
                    except OSError as error:
                        raise DockerRuntimeUnavailableError(
                            "Verified validation path is unavailable."
                        ) from error
                source_path = source_path / parts[-1]
                try:
                    source_stat = source_path.lstat()
                except OSError as error:
                    raise DockerRuntimeUnavailableError(
                        "Verified validation input became unavailable."
                    ) from error
                if (
                    not stat.S_ISREG(source_stat.st_mode)
                    or source_stat.st_size != source_file.size_bytes
                ):
                    raise DockerRuntimeUnavailableError(
                        "Verified validation input changed type or size."
                    )

                digest = hashlib.sha256()
                content = bytearray()
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(source_path, flags)
                with os.fdopen(descriptor, "rb") as source:
                    while chunk := source.read(64 * 1024):
                        content.extend(chunk)
                        if len(content) > source_file.size_bytes:
                            raise DockerRuntimeUnavailableError(
                                "Verified validation input grew unexpectedly."
                            )
                        digest.update(chunk)
                if (
                    len(content) != source_file.size_bytes
                    or digest.hexdigest() != source_file.sha256
                ):
                    raise DockerRuntimeUnavailableError("Verified validation input digest changed.")
                total_bytes += len(content)
                if total_bytes > self.settings.max_source_bytes:
                    raise DockerRuntimeUnavailableError("Validation source bytes exceed policy.")

                info = tarfile.TarInfo(source_file.path)
                info.size = len(content)
                info.mode = 0o400
                info.mtime = 0
                info.uid = 10001
                info.gid = 10001
                info.uname = "validator"
                info.gname = "validator"
                archive.addfile(info, fileobj=io.BytesIO(content))

        if output.tell() > self.settings.max_request_bytes:
            raise DockerRuntimeUnavailableError("Docker input transfer exceeds policy.")
        return output.getvalue()

    def _parse_executor_output(
        self,
        stdout: bytes,
        request: ValidationExecutionRequest,
    ) -> tuple[str, tuple[str, ...]]:
        if not stdout or len(stdout) > self.settings.max_output_bytes:
            raise DockerRuntimeUnavailableError("Fixed validator output is empty or oversized.")
        try:
            output = _ExecutorOutput.model_validate_json(stdout)
        except (ValidationError, ValueError) as error:
            raise DockerRuntimeUnavailableError("Fixed validator output is malformed.") from error
        expected_files = sum(
            1 for file in request.files if _matches_profile(file.path, request.profile)
        )
        if (
            output.profile_version != _PROFILE_VERSIONS[request.profile]
            or output.files_checked != expected_files
        ):
            raise DockerRuntimeUnavailableError(
                "Fixed validator output does not match its request."
            )
        return output.profile_version, output.diagnostics

    def _timeout_execution(self, active: _ActiveExecution) -> None:
        active.timed_out.set()
        self._stop_container(active.container)

    def _stop_container(self, container: Container) -> bool:
        try:
            container.reload()
            if container.status != "running":
                return True
            container.stop(timeout=self.settings.cleanup_grace_seconds)
            return True
        except NotFound:
            return True
        except DockerException:
            try:
                container.kill()
                return True
            except NotFound:
                return True
            except DockerException:
                return False

    def _remove_container(self, container: Container) -> bool:
        cleanup_succeeded = self._stop_container(container)
        try:
            container.remove(force=True, v=False)
        except NotFound:
            return cleanup_succeeded
        except DockerException:
            return False
        return cleanup_succeeded

    @property
    def _runtime_version(self) -> str:
        return f"{_RUNTIME_VERSION}/{self._server_version}"[:128]

    def _failed_result(
        self,
        request: ValidationExecutionRequest,
        diagnostic: str,
    ) -> ValidationExecutionResult:
        return ValidationExecutionResult(
            execution_id=request.execution_id,
            profile=request.profile,
            status=ValidationExecutionStatus.FAILED,
            exit_code=None,
            input_sha256=request.input_sha256,
            source_manifest_sha256=request.source_manifest_sha256,
            profile_version=_PROFILE_VERSIONS.get(request.profile, "unsupported-profile-v1"),
            runtime_version=self._runtime_version,
            diagnostics=(diagnostic,),
            cleanup_succeeded=True,
        )


def _matches_profile(path: str, profile: ValidationProfile) -> bool:
    if profile in {
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    }:
        return True
    if profile not in _PROFILE_SUFFIXES:
        return False
    filename = Path(path).name.casefold()
    if profile == ValidationProfile.FRONTEND_MANIFEST:
        return filename in _PROFILE_SUFFIXES[profile]
    return Path(filename).suffix.casefold() in _PROFILE_SUFFIXES[profile]
