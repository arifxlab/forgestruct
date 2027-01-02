"""Exercise a running local setup through the web proxy, API, both workers, and storage.

Set CHECK_EMAIL and CHECK_PASSWORD to the bootstrapped owner. The check signs in, creates a
project, uploads a text file, and waits for its registration and extraction. With
CHECK_RECONSTRUCTION=1 it also rebuilds a page, which needs a running validation broker.
"""

import os
import sys
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

POLL_TIMEOUT_SECONDS = 90
SAMPLE_LINE = "ForgeStruct local setup check"


def wait_until_completed(description: str, fetch_status: Callable[[], str]) -> None:
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
    status = fetch_status()
    while status not in {"completed", "succeeded"}:
        if status in {"failed", "canceled", "needs_attention", "cancelled"}:
            raise RuntimeError(f"{description} ended as {status}.")
        if time.monotonic() > deadline:
            raise TimeoutError(
                f"{description} is still {status} after {POLL_TIMEOUT_SECONDS} seconds. "
                "Check that both workers are running."
            )
        time.sleep(1)
        status = fetch_status()
    print(f"ok  {description}")


def check_local_setup(
    client: httpx.Client, email: str, password: str, *, reconstruction: bool = False
) -> None:
    def request(method: str, path: str, **options: Any) -> Any:
        response = client.request(method, path, **options)
        if response.is_error:
            raise RuntimeError(f"{method} {path} returned {response.status_code}: {response.text}")
        return response.json()

    page = client.get("/")
    if page.is_error or '<div id="root">' not in page.text:
        raise RuntimeError(f"The web application page returned {page.status_code}.")
    print("ok  web application page")
    request("GET", "/api/health/ready")
    print("ok  API readiness: PostgreSQL, Redis, and storage")

    token = request("POST", "/api/auth/login", json={"email": email, "password": password})
    client.headers["Authorization"] = f"Bearer {token['access_token']}"
    workspace_id = request("GET", "/api/workspaces")["items"][0]["id"]
    print("ok  owner sign-in and workspace")

    project = request(
        "POST",
        f"/api/workspaces/{workspace_id}/projects",
        json={"name": f"Local setup check {uuid4()}"},
    )
    files_path = f"/api/projects/{project['id']}/files"
    registration = request(
        "POST",
        files_path,
        headers={"Idempotency-Key": str(uuid4())},
        files={"upload": ("setup-check.txt", f"{SAMPLE_LINE}\n".encode(), "text/plain")},
    )
    registration_path = f"/api/projects/{project['id']}/file-registrations/{registration['id']}"
    wait_until_completed(
        "upload through the registration worker",
        lambda: str(request("GET", registration_path)["status"]),
    )

    file_id = request("GET", files_path)["items"][0]["id"]
    extraction_path = f"/api/files/{file_id}/txt-extraction"
    operation = request("POST", extraction_path)
    wait_until_completed(
        "text extraction through the processing worker",
        lambda: str(request("GET", f"/api/processing-operations/{operation['id']}")["status"]),
    )
    lines = [item["text"].strip() for item in request("GET", extraction_path)["items"]]
    if SAMPLE_LINE not in lines:
        raise RuntimeError(f"The extraction returned unexpected text: {lines}")
    print("ok  stored extraction result")
    if reconstruction:
        check_reconstruction(client, request, project["id"])


def check_reconstruction(client: httpx.Client, request: Callable[..., Any], project: str) -> None:
    files_path = f"/api/projects/{project}/files"
    registration = request(
        "POST",
        files_path,
        headers={"Idempotency-Key": str(uuid4())},
        files={"upload": ("index.html", f"<h1>{SAMPLE_LINE}</h1>".encode(), "text/html")},
    )
    registration_path = f"/api/projects/{project}/file-registrations/{registration['id']}"
    wait_until_completed(
        "upload of a page", lambda: str(request("GET", registration_path)["status"])
    )
    page = request("GET", registration_path)["file_asset_id"]
    sessions = f"/api/projects/{project}/reconstruction-projects"
    session = request("POST", sessions, json={"display_name": "Local setup check"})
    jobs = f"{sessions}/{session['id']}/jobs"
    source = {"file_asset_id": page, "source_path": "index.html", "role": "primary"}
    job = request(
        "POST",
        jobs,
        json={
            "strategy": "faithful",
            "reconstruction_mode": "reconstruction",
            "sources": [source],
        },
    )
    job_path = f"{jobs}/{job['id']}"

    def job_status() -> str:
        current = request("GET", job_path)
        for checkpoint in current["checkpoints"]:
            if current["status"] == "failed" and checkpoint["last_error_code"]:
                raise RuntimeError(f"{checkpoint['last_error_code']}: {checkpoint['last_error']}")
        return str(current["status"])

    wait_until_completed("reconstruction through the validation broker", job_status)
    package = request("GET", f"{job_path}/output-packages")[0]
    archive = client.get(f"{job_path}/output-packages/{package['id']}/archive")
    if archive.is_error or not archive.content.startswith(b"PK"):
        raise RuntimeError(f"The rebuilt project could not be downloaded: {archive.status_code}")
    print("ok  download of the rebuilt project")


def main() -> int:
    base_url = os.environ.get("CHECK_BASE_URL", "http://127.0.0.1:5173")
    try:
        with httpx.Client(base_url=base_url, timeout=30, trust_env=False) as client:
            check_local_setup(
                client,
                os.environ["CHECK_EMAIL"],
                os.environ["CHECK_PASSWORD"],
                reconstruction=os.environ.get("CHECK_RECONSTRUCTION") == "1",
            )
    except KeyError as error:
        print(f"FAILED  missing {error}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, RuntimeError, TimeoutError) as error:
        print(f"FAILED  {error or type(error).__name__}", file=sys.stderr)
        return 1
    print("The local setup works end to end.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
