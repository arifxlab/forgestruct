"""The phases of scripts.load_test, for a process that already has the disposable settings."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import socket
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID, uuid4

import httpx
from backend.app.core.auth import create_access_token
from backend.app.core.config import Settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkspaceRole
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace import Workspace
from backend.app.models.workspace_membership import WorkspaceMembership
from scripts.run_backend_tests import REPOSITORY_ROOT, DisposableServices
from sqlalchemy import text

SHORTENED = {
    "API_BODY_IDLE_TIMEOUT_SECONDS": "4",
    "API_BODY_GRACE_SECONDS": "4",
    "PROCESSING_WORKER_LEASE_SECONDS": "6",
    "PROCESSING_WORKER_LEASE_RENEWAL_SECONDS": "2",
}
USERS = 8
FILES_PER_USER = 3
FILE_SIZES = (2_000, 50_000, 400_000, 1_500_000)
FLOOD_SECONDS = 10
# A slow machine may need longer than FLOOD_SECONDS to send more requests than the limit allows.
FLOOD_MAX_SECONDS = 40
FLOOD_CONNECTIONS = 32
WAIT_SECONDS = 90


@dataclass
class Client:
    http: httpx.AsyncClient
    user_id: UUID
    project_id: UUID


@dataclass
class Measurements:
    """Latencies and statuses of each kind of request in one phase."""

    seconds: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    statuses: dict[str, Counter[int]] = field(default_factory=lambda: defaultdict(Counter))

    async def send(self, kind: str, request: Awaitable[httpx.Response]) -> httpx.Response:
        started = time.perf_counter()
        response = await request
        self.seconds[kind].append(time.perf_counter() - started)
        self.statuses[kind][response.status_code] += 1
        return response

    def percentile(self, kind: str, percent: float) -> float:
        ordered = sorted(self.seconds[kind])
        return ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)]

    def summary(self) -> dict[str, Any]:
        return {
            kind: {
                "requests": len(values),
                "statuses": {str(code): count for code, count in self.statuses[kind].items()},
                "p50_ms": round(self.percentile(kind, 50) * 1000),
                "p95_ms": round(self.percentile(kind, 95) * 1000),
                "max_ms": round(max(values) * 1000),
            }
            for kind, values in self.seconds.items()
        }


class Checks:
    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []

    def expect(self, name: str, passed: bool, observed: object) -> None:
        self.results.append({"check": name, "passed": passed, "observed": observed})
        print(f"  {'ok  ' if passed else 'FAIL'} {name}: {observed}", flush=True)


def text_file(size: int, seed: str) -> bytes:
    line = f"{seed} the quick brown fox jumps over the lazy dog\n".encode()
    return (line * (size // len(line) + 1))[:size]


async def upload(client: Client, content: bytes, measured: Measurements) -> str:
    """Upload a file as the web client does: wait when asked, and keep the idempotency key."""

    key = str(uuid4())
    for _ in range(20):
        response = await measured.send(
            "upload",
            client.http.post(
                f"/projects/{client.project_id}/files",
                files={"upload": (f"{key}.txt", content, "text/plain")},
                headers={"Idempotency-Key": key},
            ),
        )
        if response.status_code not in {429, 503}:
            response.raise_for_status()
            return str(response.json()["id"])
        await asyncio.sleep(min(float(response.headers["retry-after"]), 5))
    raise RuntimeError("The API stayed busy.")


async def wait_until[T](probe: Callable[[], Awaitable[T | None]], what: str) -> T:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        result = await probe()
        if result is not None:
            return result
        await asyncio.sleep(0.25)
    raise RuntimeError(f"Timed out while waiting for {what}.")


async def registered_file(client: Client, registration_id: str, measured: Measurements) -> str:
    async def probe() -> str | None:
        response = await measured.send(
            "registration_status",
            client.http.get(f"/projects/{client.project_id}/file-registrations/{registration_id}"),
        )
        response.raise_for_status()
        registration = response.json()
        return registration["file_asset_id"] if registration["status"] == "completed" else None

    return await wait_until(probe, "a registration")


async def extracted_lines(client: Client, file_id: str, measured: Measurements) -> int:
    async def probe() -> int | None:
        response = await measured.send(
            "extraction_result", client.http.get(f"/files/{file_id}/txt-extraction?limit=1")
        )
        if response.status_code in {404, 409}:
            return None
        response.raise_for_status()
        return int(response.json()["line_count"])

    return await wait_until(probe, "an extraction")


async def start_extraction(client: Client, file_id: str, measured: Measurements) -> None:
    response = await measured.send(
        "extraction_request", client.http.post(f"/files/{file_id}/txt-extraction")
    )
    response.raise_for_status()


async def complete_file(client: Client, content: bytes, measured: Measurements) -> bool:
    """Take one file through upload, registration, extraction and download."""

    file_id = await registered_file(client, await upload(client, content, measured), measured)
    await start_extraction(client, file_id, measured)
    lines = await extracted_lines(client, file_id, measured)
    download = await measured.send("download", client.http.get(f"/files/{file_id}/content"))
    return (
        download.status_code == 200
        and hashlib.sha256(download.content).digest() == hashlib.sha256(content).digest()
        and lines == len(content.splitlines())
    )


class Processes:
    """The API and worker processes under test."""

    def __init__(self, environment: dict[str, str], logs: Path) -> None:
        self._environment = environment
        self._logs = logs
        self.running: dict[str, subprocess.Popen[bytes]] = {}

    def start(self, name: str, *arguments: str) -> None:
        with (self._logs / f"{name}.log").open("ab") as log:
            self.running[name] = subprocess.Popen(
                [sys.executable, "-m", *arguments],
                cwd=REPOSITORY_ROOT,
                env=self._environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )

    def kill(self, name: str) -> None:
        process = self.running.pop(name)
        process.kill()
        process.wait(timeout=10)
        if os.name == "nt":
            # The interpreter of a virtual environment is a child there, and ends a moment later.
            time.sleep(1)

    def stop(self) -> None:
        for name in list(self.running):
            self.kill(name)


async def create_clients(base_url: str, count: int) -> list[Client]:
    """Create one workspace and project for each user, without the password hashing."""

    clients = []
    async with AsyncSessionFactory() as session, session.begin():
        for _ in range(count):
            user = User(id=uuid4(), email=f"load-{uuid4()}@example.test", password_hash="unused")
            workspace = Workspace(id=uuid4(), name="Load test")
            project = Project(id=uuid4(), workspace_id=workspace.id, name="Load test")
            session.add_all([user, workspace])
            await session.flush()
            session.add_all(
                [
                    project,
                    WorkspaceMembership(
                        workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
                    ),
                ]
            )
            http = httpx.AsyncClient(
                base_url=base_url,
                headers={"Authorization": f"Bearer {create_access_token(user.id)}"},
                timeout=60,
                limits=httpx.Limits(max_connections=FLOOD_CONNECTIONS),
            )
            clients.append(Client(http, user.id, project.id))
    return clients


async def steady_phase(clients: Sequence[Client], checks: Checks) -> dict[str, Any]:
    measured = Measurements()
    contents = [
        (
            client,
            text_file(FILE_SIZES[(user + index) % len(FILE_SIZES)], f"{user}-{index}"),
        )
        for user, client in enumerate(clients)
        for index in range(FILES_PER_USER)
    ]
    started = time.perf_counter()
    intact = await asyncio.gather(
        *(complete_file(client, content, measured) for client, content in contents)
    )
    elapsed = time.perf_counter() - started
    checks.expect("every file is stored, extracted and downloaded intact", all(intact), len(intact))
    server_errors = sum(
        count
        for statuses in measured.statuses.values()
        for code, count in statuses.items()
        if code >= 500 and code != 503
    )
    checks.expect("no server errors", server_errors == 0, server_errors)
    p95 = measured.percentile("registration_status", 95)
    checks.expect("p95 of a status request is below 2 s", p95 < 2, round(p95, 3))
    return {
        "files": len(contents),
        "megabytes": round(sum(len(content) for _, content in contents) / 1e6, 1),
        "seconds": round(elapsed, 1),
        "files_per_minute": round(len(contents) / elapsed * 60),
        "requests": measured.summary(),
    }


async def flood(
    abuser: Client, normal: Client, checks: Checks, *, name: str, limit: int
) -> dict[str, Any]:
    """Let one user send as much as it can while another one works normally."""

    abusive, ordinary = Measurements(), Measurements()
    started = time.monotonic()

    def is_running() -> bool:
        elapsed = time.monotonic() - started
        was_refused = abusive.statuses["read"][429] > 0
        return elapsed < (FLOOD_SECONDS if was_refused else FLOOD_MAX_SECONDS)

    async def attack() -> None:
        while is_running():
            await abusive.send("read", abuser.http.get("/workspaces"))

    async def work() -> None:
        while is_running():
            await ordinary.send("read", normal.http.get("/workspaces"))
            await asyncio.sleep(0.1)

    await asyncio.gather(work(), *(attack() for _ in range(FLOOD_CONNECTIONS)))
    accepted, refused = (abusive.statuses["read"][code] for code in (200, 429))
    # Two windows can touch the phase, and an outage moves the count to another place.
    checks.expect(f"{name}: the flood is refused", refused > 0, refused)
    checks.expect(f"{name}: at most two windows are accepted", accepted <= 2 * limit, accepted)
    checks.expect(
        f"{name}: the other user is never refused",
        set(ordinary.statuses["read"]) == {200},
        dict(ordinary.statuses["read"]),
    )
    p95 = ordinary.percentile("read", 95)
    checks.expect(f"{name}: p95 of the other user is below 1 s", p95 < 1, round(p95, 3))
    return {"flood": abusive.summary(), "other_user": ordinary.summary()}


async def slow_upload(client: Client) -> int:
    """Declare a large body, then send almost nothing. Return the status of the refusal."""

    url = client.http.base_url
    reader, writer = await asyncio.open_connection(url.host, url.port)
    writer.write(
        f"POST /projects/{client.project_id}/files HTTP/1.1\r\n"
        f"Host: {url.host}\r\n"
        f"Authorization: {client.http.headers['authorization']}\r\n"
        f"Idempotency-Key: {uuid4()}\r\n"
        "Content-Type: multipart/form-data; boundary=BOUNDARY\r\n"
        "Content-Length: 1000000\r\n\r\n--BOUNDARY\r\n".encode()
    )
    # Read while sending: the server answers and closes before the body is complete.
    answer = asyncio.create_task(reader.readline())
    try:
        async with asyncio.timeout(60):
            while not answer.done():
                writer.write(b"x")
                await asyncio.wait({answer}, timeout=1)
        return int((await answer).split()[1])
    finally:
        answer.cancel()
        writer.close()


async def slow_upload_phase(slow: Client, normal: Client, checks: Checks) -> dict[str, Any]:
    measured = Measurements()
    trickles = [asyncio.create_task(slow_upload(slow)) for _ in range(6)]
    await asyncio.sleep(1)
    await upload(normal, text_file(50_000, "during slow uploads"), measured)
    statuses = Counter(await asyncio.gather(*trickles))
    seconds = measured.seconds["upload"]
    checks.expect(
        "another user uploads at once during six slow uploads",
        len(seconds) == 1 and seconds[0] < 3,
        [round(value, 2) for value in seconds],
    )
    checks.expect("every slow upload is ended with 408", set(statuses) == {408}, dict(statuses))
    return {"slow_uploads": dict(statuses), "other_user": measured.summary()}


async def redis_outage_phase(
    services: DisposableServices, abuser: Client, normal: Client, checks: Checks, limit: int
) -> dict[str, Any]:
    measured = Measurements()
    # A paused server accepts connections and never answers, which is worse than a stopped one.
    await asyncio.to_thread(services.compose, "pause", "redis")
    try:
        intact = await complete_file(normal, text_file(50_000, "redis outage"), measured)
        checks.expect("a file is processed without Redis", intact, intact)
        result = await flood(abuser, normal, checks, name="without Redis", limit=limit)
    finally:
        await asyncio.to_thread(services.compose, "unpause", "redis")
    return {"file": measured.summary(), **result}


async def killed_worker_phase(
    processes: Processes, client: Client, checks: Checks
) -> dict[str, Any]:
    """Kill the processing worker during an extraction. Its replacement must finish everything."""

    measured = Measurements()
    contents = [text_file(1_000_000, f"killed {index}") for index in range(4)]
    files = [
        await registered_file(client, await upload(client, content, measured), measured)
        for content in contents
    ]
    for file_id in files:
        await start_extraction(client, file_id, measured)

    async def extraction_in_progress() -> bool | None:
        async with AsyncSessionFactory() as session:
            count = await session.scalar(
                text("SELECT count(*) FROM processing_operations WHERE status = 'processing'")
            )
        return True if count else None

    await wait_until(extraction_in_progress, "a running extraction")
    processes.kill("processing")
    async with AsyncSessionFactory() as session:
        interrupted = await session.scalar(
            text("SELECT count(*) FROM processing_operations WHERE status = 'processing'")
        )
    started = time.perf_counter()
    processes.start("processing", "backend.app.workers.processing")
    lines = await asyncio.gather(*(extracted_lines(client, item, measured) for item in files))
    elapsed = time.perf_counter() - started
    checks.expect("the kill interrupted an extraction", bool(interrupted), interrupted)
    checks.expect(
        "the restarted worker finishes every extraction",
        lines == [len(content.splitlines()) for content in contents],
        lines,
    )
    return {"interrupted": interrupted, "recovery_seconds": round(elapsed, 1)}


async def check_database(checks: Checks) -> None:
    """Every accepted file must have ended in exactly one finished state."""

    queries = {
        "unfinished or failed registrations": (
            "SELECT count(*) FROM file_registration_operations WHERE status <> 'completed'"
        ),
        "unfinished or failed operations": (
            "SELECT count(*) FROM processing_operations WHERE status <> 'completed'"
        ),
        "files with several extractions": (
            "SELECT count(*) FROM (SELECT 1 FROM txt_extractions GROUP BY file_asset_id "
            "HAVING count(*) > 1) AS repeated"
        ),
        "registrations without exactly one file": (
            "SELECT count(*) FROM file_registration_operations r WHERE 1 <> (SELECT count(*) "
            "FROM file_assets f WHERE f.registration_operation_id = r.id)"
        ),
    }
    async with AsyncSessionFactory() as session:
        for name, query in queries.items():
            count = await session.scalar(text(query))
            checks.expect(f"no {name}", count == 0, count)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


async def run_phases(project: str, report_path: Path) -> bool:
    services = DisposableServices(project=project)
    defaults = {
        name: Settings.model_fields[f"api_rate_limit_{name}_per_minute"].default
        for name in ("read", "write", "upload", "anonymous")
    }
    checks = Checks()
    report: dict[str, Any] = {
        "machine": {"system": platform.platform(), "cpus": os.cpu_count()},
        "configuration": {"requests_per_minute": defaults, "shortened": SHORTENED},
        "phases": {},
    }
    port = free_port()
    with TemporaryDirectory(prefix="forgestruct-load-") as directory:
        root = Path(directory)
        for name in ("storage", "staging"):
            (root / name).mkdir()
        processes = Processes(
            dict(os.environ)
            | SHORTENED
            | {f"API_RATE_LIMIT_{name.upper()}_PER_MINUTE": str(v) for name, v in defaults.items()}
            | {
                "STORAGE_LOCAL_PATH": str(root / "storage"),
                "STAGING_LOCAL_PATH": str(root / "staging"),
            },
            root,
        )
        clients: list[Client] = []
        try:
            processes.start(
                *("api", "uvicorn", "backend.app.main:app", "--port", str(port)),
                *("--no-access-log", "--log-level", "warning"),
            )
            processes.start("registration", "backend.app.workers.registration")
            processes.start("processing", "backend.app.workers.processing")
            base_url = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(base_url=base_url) as probe:

                async def alive() -> bool | None:
                    try:
                        return (await probe.get("/health/ready")).status_code == 200 or None
                    except httpx.TransportError:
                        return None

                await wait_until(alive, "the API")
            clients = await create_clients(base_url, USERS + 5)
            steady, others = clients[:USERS], clients[USERS:]
            read_limit = int(defaults["read"])
            phases: list[tuple[str, Callable[[], Awaitable[dict[str, Any]]]]] = [
                ("steady load", lambda: steady_phase(steady, checks)),
                (
                    "request flood",
                    lambda: flood(others[0], others[1], checks, name="flood", limit=read_limit),
                ),
                ("slow uploads", lambda: slow_upload_phase(others[0], others[1], checks)),
                (
                    "Redis outage",
                    lambda: redis_outage_phase(services, others[2], others[3], checks, read_limit),
                ),
                ("killed worker", lambda: killed_worker_phase(processes, others[4], checks)),
            ]
            for name, phase in phases:
                print(name, flush=True)
                report["phases"][name] = await phase()
            print("durable state", flush=True)
            await check_database(checks)
        except Exception as error:
            checks.expect("the run finished", False, f"{type(error).__name__}: {error}")
            for log in sorted(root.glob("*.log")):
                print(f"--- {log.name}\n{log.read_text(errors='replace')[-3000:]}", flush=True)
        finally:
            for client in clients:
                await client.http.aclose()
            processes.stop()
            await dispose_database_engine()
    report["checks"] = checks.results
    passed = all(result["passed"] for result in checks.results)
    report["passed"] = passed
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{'PASSED' if passed else 'FAILED'}: {report_path}")
    return passed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("services")
    parser.add_argument("report", type=Path)
    arguments = parser.parse_args()
    return 0 if asyncio.run(run_phases(arguments.services, arguments.report)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
