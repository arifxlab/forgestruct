import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from backend.app.core.auth import hash_password
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkspaceRole
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from sqlalchemy import delete

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = REPOSITORY_ROOT / "apps" / "web"


def _available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(
    url: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, Any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(url, data=body, headers=dict(headers or {}), method=method)
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as error:
        response = error

    with response:
        content = response.read()
        if not content:
            return response.status, None
        try:
            return response.status, json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return response.status, content.decode("utf-8", errors="replace")


def _read_process_log(log_file: Any) -> str:
    log_file.flush()
    log_file.seek(0)
    return log_file.read().decode("utf-8", errors="replace")


def _wait_for_http(
    url: str,
    process: subprocess.Popen[bytes],
    log_file: Any,
    process_name: str,
    timeout_seconds: float = 30,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(
                f"{process_name} exited with code {process.returncode}:\n"
                f"{_read_process_log(log_file)}"
            )
        try:
            status_code, _ = _request(url)
            if status_code == 200:
                return
        except (OSError, TimeoutError, URLError):
            pass
        time.sleep(0.1)

    raise AssertionError(
        f"{process_name} did not become ready at {url}:\n{_read_process_log(log_file)}"
    )


def _stop_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return

    try:
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            process.terminate()
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=5)


@pytest.mark.asyncio(loop_scope="module")
async def test_authenticated_request_passes_through_vite_to_fastapi() -> None:
    node_executable = shutil.which("node")
    vite_entry = WEB_ROOT / "node_modules" / "vite" / "bin" / "vite.js"
    if node_executable is None or not vite_entry.is_file():
        pytest.fail(
            "Install apps/web dependencies with npm ci before running this proxy integration test."
        )

    user_id = uuid4()
    workspace_id = uuid4()
    email = f"vite-proxy-{user_id}@example.test"
    password = "vite proxy integration password"
    workspace_name = f"Vite proxy workspace {workspace_id}"
    api_port = _available_port()
    vite_port = _available_port()
    api_process: subprocess.Popen[bytes] | None = None
    vite_process: subprocess.Popen[bytes] | None = None

    with tempfile.TemporaryFile() as api_log, tempfile.TemporaryFile() as vite_log:
        try:
            async with AsyncSessionFactory() as session, session.begin():
                user = User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password(password),
                )
                workspace = Workspace(id=workspace_id, name=workspace_name)
                membership = WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=WorkspaceRole.OWNER,
                )
                session.add_all([user, workspace, membership])

            api_env = os.environ.copy()
            api_env["PYTHONPATH"] = str(REPOSITORY_ROOT)
            api_command = [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
                "--log-level",
                "warning",
                "--no-access-log",
            ]
            creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            api_process = subprocess.Popen(
                api_command,
                cwd=REPOSITORY_ROOT,
                env=api_env,
                stdout=api_log,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
            api_origin = f"http://127.0.0.1:{api_port}"
            _wait_for_http(
                f"{api_origin}/health/live",
                api_process,
                api_log,
                "FastAPI test backend",
            )

            vite_env = os.environ.copy()
            vite_env["API_PROXY_TARGET"] = api_origin
            vite_process = subprocess.Popen(
                [
                    node_executable,
                    str(vite_entry),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(vite_port),
                    "--strictPort",
                ],
                cwd=WEB_ROOT,
                env=vite_env,
                stdout=vite_log,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
            vite_origin = f"http://127.0.0.1:{vite_port}"
            _wait_for_http(vite_origin, vite_process, vite_log, "Vite development server")

            try:
                login_status, login_response = _request(
                    f"{vite_origin}/api/auth/login",
                    method="POST",
                    payload={"email": email, "password": password},
                    headers={"Content-Type": "application/json"},
                )
            except Exception as error:
                raise AssertionError(
                    f"Login through Vite failed: {error}\n"
                    f"FastAPI log:\n{_read_process_log(api_log)}\n"
                    f"Vite log:\n{_read_process_log(vite_log)}"
                ) from error
            assert login_status == 200, login_response
            assert login_response["token_type"] == "bearer"
            access_token = login_response["access_token"]

            workspaces_status, workspaces_response = _request(
                f"{vite_origin}/api/workspaces",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            assert workspaces_status == 200, workspaces_response
            assert workspaces_response == {
                "items": [
                    {
                        "id": str(workspace_id),
                        "name": workspace_name,
                        "role": "owner",
                    }
                ]
            }

            anonymous_status, anonymous_response = _request(f"{vite_origin}/api/workspaces")
            assert anonymous_status == 401, anonymous_response
            assert anonymous_response["error"]["code"] == "unauthorized"
        finally:
            try:
                _stop_process(vite_process)
            finally:
                try:
                    _stop_process(api_process)
                finally:
                    try:
                        async with AsyncSessionFactory() as session, session.begin():
                            await session.execute(
                                delete(WorkspaceMembership).where(
                                    WorkspaceMembership.workspace_id == workspace_id
                                )
                            )
                            await session.execute(
                                delete(Workspace).where(Workspace.id == workspace_id)
                            )
                            await session.execute(delete(User).where(User.id == user_id))
                    finally:
                        await dispose_database_engine()
