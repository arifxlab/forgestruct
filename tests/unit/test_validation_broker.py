from __future__ import annotations

import asyncio
import hashlib
import tarfile
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from backend.app.validation.archive import (
    ValidationArchiveError,
    _canonical_manifest,
    build_validation_archive,
    stage_validation_archive,
)
from backend.app.validation.broker_api import create_validation_broker_app
from backend.app.validation.client import ValidationBrokerClient, ValidationBrokerClientError
from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionResult,
    ValidationExecutionStatus,
    ValidationInputFile,
    ValidationProfile,
)
from backend.app.validation.docker_runtime import _PROFILE_VERSIONS, _matches_profile
from backend.app.validation.policy import (
    ValidationLimits,
    normalize_validation_path,
    validate_input_files,
)
from pydantic import SecretStr, ValidationError

TOKEN = "V" * 43
IMAGE_ID = f"sha256:{'a' * 64}"


def make_settings(tmp_path: Path, **overrides: Any) -> ValidationBrokerSettings:
    values: dict[str, Any] = {
        "_env_file": None,
        "broker_token": SecretStr(TOKEN),
        "executor_image": IMAGE_ID,
        "staging_directory": tmp_path,
    }
    values.update(overrides)
    return ValidationBrokerSettings(**values)


def make_request(
    tmp_path: Path,
    *,
    execution_id=None,
    profile: ValidationProfile = ValidationProfile.JAVASCRIPT_SYNTAX,
    files: tuple[tuple[str, bytes], ...] = (("src/app.js", b"const ready = true;"),),
    source_manifest_sha256: str = "b" * 64,
    limits: ValidationLimits | None = None,
) -> tuple[ValidationExecutionRequest, Path]:
    archive_path = tmp_path / f"{uuid4()}.tar"
    request = build_validation_archive(
        archive_path,
        execution_id=execution_id or uuid4(),
        profile=profile,
        source_manifest_sha256=source_manifest_sha256,
        files=files,
        limits=limits or ValidationLimits(),
    )
    return request, archive_path


def make_result(request: ValidationExecutionRequest, **overrides: Any) -> ValidationExecutionResult:
    values = {
        "execution_id": request.execution_id,
        "profile": request.profile,
        "status": ValidationExecutionStatus.SUCCEEDED,
        "exit_code": 0,
        "input_sha256": request.input_sha256,
        "source_manifest_sha256": request.source_manifest_sha256,
        "profile_version": "static-profile-v1",
        "runtime_version": "mock-runtime-v1",
        "diagnostics": (),
        "cleanup_succeeded": True,
    }
    values.update(overrides)
    return ValidationExecutionResult(**values)


@pytest.mark.parametrize(
    "profile",
    [
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    ],
)
def test_generated_project_profiles_are_fixed_and_cover_all_project_files(
    tmp_path: Path,
    profile: ValidationProfile,
) -> None:
    files = (
        ("index.html", b'<div id="root"></div>'),
        ("src/App.tsx", b"export default function App() { return <main />; }"),
        ("public/source/index.html", b"<main>preserved source</main>"),
    )
    request, archive_path = make_request(tmp_path, profile=profile, files=files)
    staged = tmp_path / f"staged-{uuid4()}"
    staged.mkdir()

    result = stage_validation_archive(
        archive_path,
        staged,
        execution_id=request.execution_id,
        profile=request.profile,
        source_manifest_sha256=request.source_manifest_sha256,
        input_sha256=request.input_sha256,
        limits=ValidationLimits(),
    )

    assert tuple(item.path for item in result.files) == tuple(sorted(item[0] for item in files))
    assert _matches_profile("src/App.tsx", profile)
    assert _matches_profile("public/source/index.html", profile)
    assert _PROFILE_VERSIONS[profile] == "generated-project-profile-v1"


def test_composite_generated_validation_profile_cannot_be_executed_by_broker() -> None:
    with pytest.raises(ValueError):
        ValidationProfile("generated_project_mandatory")


class FakeRuntime:
    def __init__(self) -> None:
        self.requests: list[ValidationExecutionRequest] = []
        self.sources: list[dict[str, bytes]] = []
        self.preflight_calls = 0
        self.canceled: list[object] = []
        self.diagnostics: tuple[str, ...] = ()

    def preflight(self) -> None:
        self.preflight_calls += 1

    def execute(
        self, request: ValidationExecutionRequest, source_root: Path
    ) -> ValidationExecutionResult:
        self.requests.append(request)
        self.sources.append(
            {
                path.relative_to(source_root).as_posix(): path.read_bytes()
                for path in source_root.rglob("*")
                if path.is_file()
            }
        )
        return make_result(request, diagnostics=self.diagnostics)

    def cancel(self, execution_id) -> bool:
        self.canceled.append(execution_id)
        return True


def test_closed_request_rejects_arbitrary_runtime_fields() -> None:
    payload = {
        "execution_id": str(uuid4()),
        "profile": ValidationProfile.JAVASCRIPT_SYNTAX.value,
        "files": [{"path": "src/app.js", "size_bytes": 3, "sha256": "a" * 64}],
        "input_sha256": "b" * 64,
        "source_manifest_sha256": "c" * 64,
        "command": "sh -c arbitrary",
        "mounts": ["/host:/input"],
        "environment": {"SECRET": "value"},
    }
    with pytest.raises(ValidationError):
        ValidationExecutionRequest.model_validate(payload)
    with pytest.raises(ValueError):
        ValidationProfile("arbitrary_command")


@pytest.mark.parametrize(
    "path",
    [
        "../secret.js",
        "src/../../secret.js",
        "/etc/passwd",
        "C:/project.js",
        "src\\project.js",
        ".forgestruct/manifest.json",
        ".FORGESTRUCT/manifest.json",
        "src//project.js",
        "src/./project.js",
    ],
)
def test_validation_paths_reject_unsafe_forms(path: str) -> None:
    with pytest.raises(ValueError):
        normalize_validation_path(path)


def test_validation_path_normalizes_unicode_and_input_paths_cannot_collide(
    tmp_path: Path,
) -> None:
    normalized = normalize_validation_path("cafe\u0301/app.ts")
    assert normalized == "caf\u00e9/app.ts"
    settings = make_settings(tmp_path)
    inputs = (
        ValidationInputFile(path="src/App.tsx", size_bytes=1, sha256="a" * 64),
        ValidationInputFile(path="src/app.tsx", size_bytes=1, sha256="b" * 64),
    )
    with pytest.raises(ValueError, match="duplicate"):
        validate_input_files(inputs, settings.limits)


def test_validation_limits_reject_file_count_size_and_empty_manifest(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_files=1, max_file_bytes=3, max_source_bytes=3)
    one_file = ValidationInputFile(path="a.js", size_bytes=3, sha256="a" * 64)
    assert validate_input_files((one_file,), settings.limits) == (one_file,)
    too_large = one_file.model_copy(update={"size_bytes": 4})
    with pytest.raises(ValueError, match="size"):
        validate_input_files((too_large,), settings.limits)
    with pytest.raises(ValueError, match="count"):
        validate_input_files(
            (one_file, one_file.model_copy(update={"path": "b.js"})), settings.limits
        )
    with pytest.raises(ValueError, match="count"):
        validate_input_files((), settings.limits)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"broker_token": SecretStr("short")}, "high-entropy"),
        ({"executor_image": "forgestruct/validator:latest"}, "SHA-256"),
        ({"executor_image": ""}, "SHA-256"),
        ({"docker_host": "tcp://docker:2375"}, "Unix socket"),
        ({"max_request_bytes": 100}, "Request limit"),
    ],
)
def test_broker_configuration_fails_closed(
    tmp_path: Path, overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(tmp_path, **overrides)


def test_broker_configuration_exposes_only_fixed_bounded_policy(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    assert settings.executor_image == IMAGE_ID
    assert settings.docker_host.startswith("unix:///")
    assert settings.limits.max_files == 256
    assert settings.limits.max_source_bytes == 16_777_216


def test_broker_loads_scoped_token_file_without_a_raw_token_environment_value(
    tmp_path: Path,
) -> None:
    token_file = tmp_path / "broker-token"
    token_file.write_text(TOKEN, encoding="utf-8")
    settings = ValidationBrokerSettings(
        _env_file=None,
        broker_token_file=token_file,
        executor_image=IMAGE_ID,
        staging_directory=tmp_path,
    )
    assert settings.broker_token.get_secret_value() == TOKEN


def test_broker_rejects_oversized_or_missing_token_files(tmp_path: Path) -> None:
    oversized_file = tmp_path / "oversized-token"
    oversized_file.write_text("T" * 4097, encoding="utf-8")
    with pytest.raises(ValidationError, match="small regular file"):
        ValidationBrokerSettings(
            _env_file=None,
            broker_token_file=oversized_file,
            executor_image=IMAGE_ID,
            staging_directory=tmp_path,
        )
    with pytest.raises(ValidationError, match="cannot be read"):
        ValidationBrokerSettings(
            _env_file=None,
            broker_token_file=tmp_path / "missing" / "missing-token",
            executor_image=IMAGE_ID,
            staging_directory=tmp_path,
        )


def test_broker_treats_empty_token_file_override_as_unset(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="is required"):
        ValidationBrokerSettings(
            _env_file=None,
            broker_token_file="",
            executor_image=IMAGE_ID,
            staging_directory=tmp_path,
        )


def test_broker_token_directory_rejects_additional_credentials(tmp_path: Path) -> None:
    token_file = tmp_path / "validation_broker_token"
    token_file.write_text(TOKEN, encoding="utf-8")
    (tmp_path / "database-password").write_text("not-a-token", encoding="utf-8")
    with pytest.raises(ValidationError, match="only this token file"):
        ValidationBrokerSettings(
            _env_file=None,
            broker_token_file=token_file,
            executor_image=IMAGE_ID,
            staging_directory=tmp_path,
        )


def test_archive_round_trip_verifies_manifest_content_and_hashes(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    request, archive_path = make_request(tmp_path)
    destination = tmp_path / "staged"
    destination.mkdir()
    verified = stage_validation_archive(
        archive_path,
        destination,
        execution_id=request.execution_id,
        profile=request.profile,
        source_manifest_sha256=request.source_manifest_sha256,
        input_sha256=request.input_sha256,
        limits=settings.limits,
    )
    assert verified == request
    assert (destination / "src" / "app.js").read_bytes() == b"const ready = true;"


def test_archive_tampering_is_rejected_before_staging(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    request, archive_path = make_request(tmp_path)
    content = archive_path.read_bytes()
    archive_path.write_bytes(content[:-1024] + b"X" + content[-1023:])
    destination = tmp_path / "staged"
    destination.mkdir()
    with pytest.raises(ValidationArchiveError, match="digest"):
        stage_validation_archive(
            archive_path,
            destination,
            execution_id=request.execution_id,
            profile=request.profile,
            source_manifest_sha256=request.source_manifest_sha256,
            input_sha256=request.input_sha256,
            limits=settings.limits,
        )
    assert list(destination.iterdir()) == []


def _write_malicious_archive(path: Path, *, source_path: str, member_kind: str) -> str:
    content = b"alert('not executed');"
    record = ValidationInputFile(
        path=source_path,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    manifest = _canonical_manifest((record,), "b" * 64)
    with tarfile.open(path, mode="w", format=tarfile.PAX_FORMAT) as archive:
        manifest_info = tarfile.TarInfo(".forgestruct/manifest.json")
        manifest_info.size = len(manifest)
        archive.addfile(manifest_info, fileobj=_Bytes(manifest))
        info = tarfile.TarInfo(source_path)
        if member_kind == "symlink":
            info.type = tarfile.SYMTYPE
            info.linkname = "../../outside.js"
        elif member_kind == "fifo":
            info.type = tarfile.FIFOTYPE
            info.size = 0
        else:
            info.size = len(content)
        archive.addfile(info, fileobj=_Bytes(content) if member_kind == "regular" else None)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _Bytes:
    def __init__(self, value: bytes) -> None:
        self.value = value
        self.offset = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self.value) - self.offset
        result = self.value[self.offset : self.offset + size]
        self.offset += len(result)
        return result


@pytest.mark.parametrize(
    ("source_path", "member_kind"),
    [
        ("../outside.js", "regular"),
        ("src/link.js", "symlink"),
        ("src/pipe.js", "fifo"),
    ],
)
def test_broker_rejects_traversal_and_symlink_archive_members(
    tmp_path: Path, source_path: str, member_kind: str
) -> None:
    settings = make_settings(tmp_path)
    archive_path = tmp_path / "malicious.tar"
    digest = _write_malicious_archive(
        archive_path, source_path=source_path, member_kind=member_kind
    )
    destination = tmp_path / "staged"
    destination.mkdir()
    with pytest.raises(ValidationArchiveError):
        stage_validation_archive(
            archive_path,
            destination,
            execution_id=uuid4(),
            profile=ValidationProfile.JAVASCRIPT_SYNTAX,
            source_manifest_sha256="b" * 64,
            input_sha256=digest,
            limits=settings.limits,
        )
    assert list(destination.iterdir()) == []


@pytest.mark.asyncio
async def test_broker_api_requires_auth_and_rejects_unexpected_query(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    runtime = FakeRuntime()
    app = create_validation_broker_app(runtime, settings)
    request, archive_path = make_request(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://broker") as client:
        unauthenticated = await client.post(
            "/internal/v1/validations", content=archive_path.read_bytes()
        )
        headers = _request_headers(request)
        headers["Authorization"] = f"Bearer {TOKEN}"
        unexpected_query = await client.post(
            "/internal/v1/validations?command=sh",
            headers=headers,
            content=archive_path.read_bytes(),
        )
    assert unauthenticated.status_code == 401
    assert unexpected_query.status_code == 400
    assert runtime.requests == []


@pytest.mark.asyncio
async def test_broker_api_executes_only_validated_profile_and_sanitizes_results(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    runtime = FakeRuntime()
    runtime.diagnostics = ("token=supersecret /var/lib/forgestruct/private.js:4",)
    app = create_validation_broker_app(runtime, settings)
    request, archive_path = make_request(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://broker") as client:
        response = await client.post(
            "/internal/v1/validations",
            headers={"Authorization": f"Bearer {TOKEN}", **_request_headers(request)},
            content=archive_path.read_bytes(),
        )
    assert response.status_code == 200
    result = ValidationExecutionResult.model_validate_json(response.content)
    assert result.status == ValidationExecutionStatus.SUCCEEDED
    assert result.cleanup_succeeded
    assert runtime.sources == [{"src/app.js": b"const ready = true;"}]
    assert "supersecret" not in result.diagnostics[0]
    assert "/var/lib" not in result.diagnostics[0]
    assert runtime.preflight_calls == 1


@pytest.mark.asyncio
async def test_broker_api_rejects_duplicate_execution_ids(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    runtime = FakeRuntime()
    app = create_validation_broker_app(runtime, settings)
    request, archive_path = make_request(tmp_path)
    headers = {"Authorization": f"Bearer {TOKEN}", **_request_headers(request)}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://broker") as client:
        first = await client.post(
            "/internal/v1/validations", headers=headers, content=archive_path.read_bytes()
        )
        replay = await client.post(
            "/internal/v1/validations", headers=headers, content=archive_path.read_bytes()
        )
    assert first.status_code == 200
    assert replay.status_code == 409
    assert len(runtime.requests) == 1


@pytest.mark.asyncio
async def test_broker_api_times_out_slow_request_uploads(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_upload_seconds=0.01)
    runtime = FakeRuntime()
    app = create_validation_broker_app(runtime, settings)
    request, _ = make_request(tmp_path)

    async def slow_body():
        yield b"incomplete"
        await asyncio.sleep(0.05)
        yield b"request"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://broker") as client:
        response = await client.post(
            "/internal/v1/validations",
            headers={"Authorization": f"Bearer {TOKEN}", **_request_headers(request)},
            content=slow_body(),
        )
    assert response.status_code == 408, response.text
    assert runtime.requests == []


@pytest.mark.asyncio
async def test_worker_client_streams_bounded_archive_and_validates_broker_response(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    runtime = FakeRuntime()
    app = create_validation_broker_app(runtime, settings)
    request, archive_path = make_request(tmp_path)
    client = ValidationBrokerClient(
        base_url="http://validation-broker",
        token=SecretStr(TOKEN),
        timeout_seconds=5,
        max_request_bytes=settings.max_request_bytes,
        transport_factory=lambda: httpx.ASGITransport(app=app),
    )
    result = await client.execute(request, archive_path)
    assert result.execution_id == request.execution_id
    assert result.input_sha256 == request.input_sha256
    assert runtime.sources == [{"src/app.js": b"const ready = true;"}]


@pytest.mark.asyncio
async def test_worker_client_rejects_malformed_or_oversized_broker_responses(
    tmp_path: Path,
) -> None:
    request, archive_path = make_request(tmp_path)

    def malformed_response(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    malformed_client = ValidationBrokerClient(
        base_url="http://validation-broker",
        token=SecretStr(TOKEN),
        timeout_seconds=5,
        max_request_bytes=ValidationLimits().max_request_bytes,
        transport_factory=lambda: httpx.MockTransport(malformed_response),
    )
    with pytest.raises(ValidationBrokerClientError, match="malformed"):
        await malformed_client.execute(request, archive_path)

    oversized_client = ValidationBrokerClient(
        base_url="http://validation-broker",
        token=SecretStr(TOKEN),
        timeout_seconds=5,
        max_request_bytes=ValidationLimits().max_request_bytes,
        max_response_bytes=8,
        transport_factory=lambda: httpx.MockTransport(
            lambda _: httpx.Response(200, content=b"x" * 9)
        ),
    )
    with pytest.raises(ValidationBrokerClientError, match="exceeds configured bounds"):
        await oversized_client.execute(request, archive_path)


def _request_headers(request: ValidationExecutionRequest) -> dict[str, str]:
    return {
        "Content-Type": "application/x-tar",
        "X-Execution-ID": str(request.execution_id),
        "X-Validation-Profile": request.profile.value,
        "X-Input-SHA256": request.input_sha256,
        "X-Source-Manifest-SHA256": request.source_manifest_sha256,
    }
