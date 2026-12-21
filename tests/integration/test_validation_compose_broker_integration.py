from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from uuid import uuid4

import docker
import pytest
from backend.app.validation.archive import build_validation_archive
from backend.app.validation.contracts import ValidationProfile
from backend.app.validation.policy import ValidationLimits
from docker.errors import DockerException, NotFound

_BROKER_NAME = os.environ.get("FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER")


@pytest.mark.asyncio
@pytest.mark.skipif(
    not _BROKER_NAME,
    reason="Set FORGESTRUCT_VALIDATION_BROKER_TEST_CONTAINER for the Compose broker smoke test.",
)
async def test_live_compose_broker_accepts_authenticated_fixed_profile(
    tmp_path: Path,
) -> None:
    assert _BROKER_NAME is not None
    client = docker.from_env(timeout=15)
    try:
        broker = client.containers.get(_BROKER_NAME)
    except (DockerException, NotFound) as error:
        client.close()
        pytest.skip(f"Configured Compose broker is unavailable: {type(error).__name__}")

    broker.reload()
    attrs = broker.attrs
    host = attrs["HostConfig"]
    networks = attrs["NetworkSettings"]["Networks"]
    mounts = attrs["Mounts"]
    environment_names = {value.partition("=")[0] for value in attrs["Config"].get("Env", [])}
    assert attrs["Config"]["User"] == "10001:10001"
    assert host["Privileged"] is False
    assert host["ReadonlyRootfs"] is True
    assert "ALL" in host["CapDrop"]
    assert host["PidsLimit"] == 64
    assert len(host["Binds"]) == 2
    assert any(
        value.startswith("/var/run/docker.sock:/var/run/docker.sock") for value in host["Binds"]
    )
    assert {mount["Destination"] for mount in mounts} == {
        "/run/secrets",
        "/var/run/docker.sock",
    }
    token_mount = next(mount for mount in mounts if mount["Destination"] == "/run/secrets")
    assert token_mount["Type"] == "bind"
    assert token_mount["RW"] is False
    assert len(networks) == 1
    assert next(iter(networks)).endswith("_forgestruct-validation-control")
    assert all(value is None for value in attrs["NetworkSettings"]["Ports"].values())
    assert "VALIDATION_BROKER_TOKEN_FILE" in environment_names
    assert not any(
        name in environment_names
        for name in (
            "DATABASE_URL",
            "POSTGRES_PASSWORD",
            "REDIS_URL",
            "SECRET_KEY",
            "GEMINI_API_KEY",
            "VALIDATION_BROKER_TOKEN",
        )
    )

    archive_path = tmp_path / "compose-input.tar"
    request = build_validation_archive(
        archive_path,
        execution_id=uuid4(),
        profile=ValidationProfile.JAVASCRIPT_SYNTAX,
        source_manifest_sha256="e" * 64,
        files=(("src/compose-smoke.js", b"const smoke = true;"),),
        limits=ValidationLimits(),
    )
    remote_path = f"/tmp/compose-smoke-{uuid4().hex}.tar"
    archive_base64 = base64.b64encode(archive_path.read_bytes()).decode("ascii")

    script = " ".join(
        (
            "from pathlib import Path; import base64, httpx, json;",
            f"request_path = Path({remote_path!r});",
            f"request_path.write_bytes(base64.b64decode({archive_base64!r}));",
            "token = Path('/run/secrets/validation_broker_token').read_text(",
            "encoding='utf-8').strip();",
            "headers = {",
            "'Authorization': 'Bearer ' + token,",
            "'Content-Type': 'application/x-tar',",
            f"'X-Execution-ID': {str(request.execution_id)!r},",
            f"'X-Validation-Profile': {request.profile.value!r},",
            f"'X-Input-SHA256': {request.input_sha256!r},",
            f"'X-Source-Manifest-SHA256': {request.source_manifest_sha256!r},",
            "};",
            "response = httpx.post('http://127.0.0.1:8081/internal/v1/validations',",
            "headers=headers, content=request_path.read_bytes(), timeout=90, trust_env=False);",
            "payload = response.json();",
            "print(json.dumps({'http_status': response.status_code,",
            "'status': payload.get('status'),",
            "'cleanup_succeeded': payload.get('cleanup_succeeded'),",
            "'source_manifest_sha256': payload.get('source_manifest_sha256')}, sort_keys=True));",
        )
    )
    try:
        execution = broker.exec_run(["python", "-c", script], demux=False)
        assert execution.exit_code == 0, execution.output
        result = json.loads(execution.output)
        assert result["http_status"] == 200
        assert result["status"] == "succeeded"
        assert result["cleanup_succeeded"] is True
        assert result["source_manifest_sha256"] == request.source_manifest_sha256
    finally:
        broker.exec_run(
            [
                "python",
                "-c",
                f"from pathlib import Path; Path({remote_path!r}).unlink(missing_ok=True)",
            ],
            demux=False,
        )
        client.close()
