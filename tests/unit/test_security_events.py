import json
import logging

import pytest
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.logging import JsonFormatter
from backend.app.core.request_context import RequestContextMiddleware
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("status_code", "event"),
    [
        (401, "authentication_failed"),
        (403, "authorization_denied"),
        (429, "request_throttled"),
        (404, None),
        (409, None),
    ],
)
def test_refusals_are_logged_with_their_source_and_nothing_secret(
    status_code: int, event: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    application = FastAPI()
    register_exception_handlers(application)
    application.add_middleware(RequestContextMiddleware)

    @application.get("/resource")
    async def refuse() -> None:
        raise HTTPException(status_code=status_code, detail="internal detail")

    with TestClient(application) as client, caplog.at_level(logging.WARNING):
        client.get(
            "/resource?password=query-secret", headers={"Authorization": "Bearer header-secret"}
        )

    logged = [
        json.loads(JsonFormatter().format(record))
        for record in caplog.records
        if record.name == "forgestruct.security"
    ]
    assert [entry["event"] for entry in logged] == ([event] if event else [])
    for entry in logged:
        assert (entry["method"], entry["path"]) == ("GET", "/resource")
        assert entry["source_address"] == "testclient"
        assert "secret" not in json.dumps(entry)
        assert "internal detail" not in json.dumps(entry)
