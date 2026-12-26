from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

import pytest
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.request_body_limit import RequestBodyLimitMiddleware
from backend.app.core.request_context import RequestContextMiddleware
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def test_app() -> tuple[FastAPI, list[str]]:
    application = FastAPI()
    register_exception_handlers(application)
    endpoint_calls: list[str] = []
    application.add_middleware(
        RequestBodyLimitMiddleware,
        max_request_body_bytes=1024,
        max_upload_size_bytes=2048,
    )
    application.add_middleware(RequestContextMiddleware)

    @application.post("/payload")
    async def receive_payload(request: Request) -> dict[str, int]:
        body = await request.body()
        endpoint_calls.append("payload")
        return {"size": len(body)}

    @application.post("/projects/{project_id}/files")
    async def receive_upload(
        project_id: str,
        upload: Annotated[UploadFile, File()],
    ) -> dict[str, int]:
        endpoint_calls.append("upload")
        return {"size": len(await upload.read())}

    return application, endpoint_calls


def test_rejects_large_declared_request_body_before_endpoint_parsing(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    with TestClient(application) as client:
        response = client.post("/payload", content=b"x" * 1025)

    assert response.status_code == 413
    assert response.headers.get("x-request-id")
    assert response.json()["error"]["code"] == "payload_too_large"
    assert endpoint_calls == []


@pytest.mark.asyncio
async def test_rejects_streamed_request_body_without_content_length(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    transport = ASGITransport(app=application)

    async def body_chunks() -> AsyncIterator[bytes]:
        yield b"a" * 600
        yield b"b" * 600

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/payload", content=body_chunks())

    assert response.status_code == 413
    assert endpoint_calls == []


def test_rejects_oversized_multipart_body_before_parser_spools_file(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    with TestClient(application) as client:
        response = client.post(
            f"/projects/{uuid4()}/files",
            files={"upload": ("large.txt", b"x" * 4096, "text/plain")},
        )

    assert response.status_code == 413
    assert response.headers.get("x-request-id")
    assert response.json()["error"]["code"] == "payload_too_large"
    assert endpoint_calls == []


def test_allows_upload_within_file_limit_and_multipart_overhead(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    with TestClient(application) as client:
        response = client.post(
            f"/projects/{uuid4()}/files/",
            files={"upload": ("small.txt", b"x" * 2048, "text/plain")},
        )

    assert response.status_code == 200
    assert response.json() == {"size": 2048}
    assert endpoint_calls == ["upload"]


def _upload_scope(path: str, root_path: str = "") -> dict[str, object]:
    return {"type": "http", "method": "POST", "path": path, "root_path": root_path}


@pytest.mark.parametrize(
    ("path", "root_path", "is_upload"),
    [
        ("/projects/abc/files", "", True),
        ("/api/projects/abc/files", "/api", True),
        ("/api/projects/abc/files/", "/api/", True),
        ("/projects/abc/files", "/api", True),
        ("/api/projects/abc/files", "", False),
        ("/apiary/projects/abc/files", "/api", False),
        ("/api/projects/abc/other", "/api", False),
    ],
)
def test_upload_allowance_ignores_the_proxy_root_path(
    path: str, root_path: str, is_upload: bool
) -> None:
    scope = _upload_scope(path, root_path)

    assert RequestBodyLimitMiddleware._is_upload_request(scope) is is_upload


def test_allows_upload_above_the_general_limit_behind_a_root_path(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    with TestClient(application, root_path="/api") as client:
        response = client.post(
            f"/api/projects/{uuid4()}/files",
            files={"upload": ("medium.txt", b"x" * 2048, "text/plain")},
        )

    assert response.status_code == 200
    assert response.json() == {"size": 2048}
    assert endpoint_calls == ["upload"]


def test_general_limit_still_applies_behind_a_root_path(
    test_app: tuple[FastAPI, list[str]],
) -> None:
    application, endpoint_calls = test_app
    with TestClient(application, root_path="/api") as client:
        response = client.post("/api/payload", content=b"x" * 1025)

    assert response.status_code == 413
    assert endpoint_calls == []
