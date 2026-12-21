from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import stat
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Protocol
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from backend.app.validation.archive import ValidationArchiveError, stage_validation_archive
from backend.app.validation.config import ValidationBrokerSettings
from backend.app.validation.contracts import (
    ValidationExecutionRequest,
    ValidationExecutionResult,
    ValidationProfile,
)
from backend.app.validation.policy import sanitize_diagnostic, sanitize_diagnostics

logger = logging.getLogger(__name__)
_SHA256_PATTERN = re.compile(r"[a-f0-9]{64}")
_MAX_RESPONSE_BYTES = 65_536


class RuntimeAdapter(Protocol):
    def preflight(self) -> None: ...

    def execute(
        self,
        request: ValidationExecutionRequest,
        source_root: Path,
    ) -> ValidationExecutionResult: ...

    def cancel(self, execution_id: UUID) -> bool: ...


class _ExecutionIdRegistry:
    def __init__(self, maximum_entries: int = 4096) -> None:
        self._maximum_entries = maximum_entries
        self._recent: OrderedDict[UUID, None] = OrderedDict()
        self._lock = asyncio.Lock()

    async def reserve(self, execution_id: UUID) -> bool:
        async with self._lock:
            if execution_id in self._recent:
                return False
            self._recent[execution_id] = None
            if len(self._recent) > self._maximum_entries:
                self._recent.popitem(last=False)
            return True


def create_validation_broker_app(
    runtime: RuntimeAdapter,
    settings: ValidationBrokerSettings,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    concurrency = asyncio.Semaphore(settings.max_concurrent_executions)
    execution_ids = _ExecutionIdRegistry()

    def authorized(request: Request) -> bool:
        values = request.headers.getlist("authorization")
        if len(values) != 1 or not values[0].startswith("Bearer "):
            return False
        broker_token = settings.broker_token
        if broker_token is None:
            return False
        supplied = values[0][len("Bearer ") :]
        return hmac.compare_digest(supplied, broker_token.get_secret_value())

    def ensure_staging_root() -> None:
        settings.staging_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = settings.staging_directory.lstat()
        current_uid = os.getuid() if hasattr(os, "getuid") else info.st_uid
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != current_uid:
            raise RuntimeError("Private staging directory is unsafe.")
        os.chmod(settings.staging_directory, 0o700)

    @app.get("/internal/v1/health")
    async def readiness() -> JSONResponse:
        try:
            await asyncio.to_thread(runtime.preflight)
        except Exception as error:
            logger.warning(
                "Validation runtime preflight failed",
                extra={"exception_type": type(error).__name__},
            )
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.post("/internal/v1/validations")
    async def execute_validation(request: Request) -> Response:
        if not authorized(request):
            return JSONResponse({"detail": "Unauthorized."}, status_code=401)
        if (
            request.query_params
            or request.headers.get("content-encoding", "identity") != "identity"
        ):
            return JSONResponse({"detail": "Request format is not supported."}, status_code=400)
        if (
            request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
            != "application/x-tar"
        ):
            return JSONResponse({"detail": "Request format is not supported."}, status_code=415)
        if request.headers.get("transfer-encoding") and request.headers.get("content-length"):
            return JSONResponse({"detail": "Request framing is invalid."}, status_code=400)

        try:
            execution_id_text = request.headers.get("x-execution-id", "")
            execution_id = UUID(execution_id_text)
            if str(execution_id) != execution_id_text:
                raise ValueError("noncanonical id")
            profile = ValidationProfile(request.headers.get("x-validation-profile", ""))
            input_sha256 = request.headers.get("x-input-sha256", "")
            source_manifest_sha256 = request.headers.get("x-source-manifest-sha256", "")
            if (
                _SHA256_PATTERN.fullmatch(input_sha256) is None
                or _SHA256_PATTERN.fullmatch(source_manifest_sha256) is None
            ):
                raise ValueError("invalid digest")
        except ValueError:
            return JSONResponse(
                {"detail": "Validation request metadata is invalid."}, status_code=400
            )

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) < 0 or int(content_length) > settings.max_request_bytes:
                    return JSONResponse(
                        {"detail": "Validation input exceeds limits."}, status_code=413
                    )
            except ValueError:
                return JSONResponse({"detail": "Request framing is invalid."}, status_code=400)

        if not await execution_ids.reserve(execution_id):
            return JSONResponse(
                {"detail": "Execution identifier was already used."}, status_code=409
            )
        try:
            await asyncio.wait_for(concurrency.acquire(), timeout=1.0)
        except TimeoutError:
            return JSONResponse({"detail": "Validation capacity is unavailable."}, status_code=503)

        started = False
        try:
            await asyncio.to_thread(ensure_staging_root)
            with tempfile.TemporaryDirectory(
                prefix="run-", dir=settings.staging_directory
            ) as temporary_directory:
                run_root = Path(temporary_directory)
                archive_path = run_root / "request.tar"
                total_bytes = 0
                upload_deadline = asyncio.timeout(settings.max_upload_seconds)
                try:
                    with archive_path.open("xb") as archive_file:
                        async with upload_deadline:
                            async for chunk in request.stream():
                                total_bytes += len(chunk)
                                if total_bytes > settings.max_request_bytes:
                                    return JSONResponse(
                                        {"detail": "Validation input exceeds limits."},
                                        status_code=413,
                                    )
                                archive_file.write(chunk)
                except OSError:
                    if upload_deadline.expired():
                        return JSONResponse(
                            {"detail": "Validation input upload timed out."}, status_code=408
                        )
                    return JSONResponse(
                        {"detail": "Validation input could not be staged."}, status_code=503
                    )
                except TimeoutError:
                    return JSONResponse(
                        {"detail": "Validation input upload timed out."}, status_code=408
                    )

                source_root = run_root / "source"
                source_root.mkdir(mode=0o700)
                try:
                    staged_request = await asyncio.to_thread(
                        stage_validation_archive,
                        archive_path,
                        source_root,
                        execution_id=execution_id,
                        profile=profile,
                        source_manifest_sha256=source_manifest_sha256,
                        input_sha256=input_sha256,
                        limits=settings.limits,
                    )
                    _validate_profile_files(staged_request)
                    await asyncio.to_thread(runtime.preflight)
                except (ValidationArchiveError, ValueError):
                    return JSONResponse(
                        {"detail": "Validation input is malformed or unsafe."}, status_code=400
                    )
                except Exception as error:
                    logger.warning(
                        "Validation runtime refused execution",
                        extra={
                            "execution_id": str(execution_id),
                            "exception_type": type(error).__name__,
                        },
                    )
                    return JSONResponse(
                        {"detail": "Validation runtime is unavailable."}, status_code=503
                    )

                started = True
                try:
                    result = await asyncio.to_thread(runtime.execute, staged_request, source_root)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    logger.warning(
                        "Validation runtime execution failed",
                        extra={
                            "execution_id": str(execution_id),
                            "exception_type": type(error).__name__,
                        },
                    )
                    return JSONResponse(
                        {"detail": "Validation execution failed safely."}, status_code=503
                    )

                if (
                    result.execution_id != staged_request.execution_id
                    or result.profile != staged_request.profile
                    or not hmac.compare_digest(result.input_sha256, staged_request.input_sha256)
                    or not hmac.compare_digest(
                        result.source_manifest_sha256,
                        staged_request.source_manifest_sha256,
                    )
                ):
                    return JSONResponse(
                        {"detail": "Validation result lineage is invalid."}, status_code=502
                    )
                result = result.model_copy(
                    update={
                        "diagnostics": sanitize_diagnostics(result.diagnostics, settings.limits),
                        "profile_version": sanitize_diagnostic(result.profile_version, max_chars=64)
                        or "unknown",
                        "runtime_version": sanitize_diagnostic(
                            result.runtime_version, max_chars=128
                        )
                        or "unknown",
                    }
                )
                body = result.model_dump_json().encode("utf-8")
                if len(body) > min(settings.max_output_bytes, _MAX_RESPONSE_BYTES):
                    return JSONResponse(
                        {"detail": "Validation result exceeds limits."}, status_code=502
                    )
                return Response(content=body, status_code=200, media_type="application/json")
        except asyncio.CancelledError:
            if started:
                try:
                    await asyncio.shield(asyncio.to_thread(runtime.cancel, execution_id))
                except Exception as error:
                    logger.error(
                        "Validation runtime cancellation cleanup failed",
                        extra={
                            "execution_id": str(execution_id),
                            "exception_type": type(error).__name__,
                        },
                    )
            raise
        finally:
            concurrency.release()

    @app.post("/internal/v1/validations/{execution_id}/cancel")
    async def cancel_validation(execution_id: str, request: Request) -> JSONResponse:
        if not authorized(request):
            return JSONResponse({"detail": "Unauthorized."}, status_code=401)
        if request.headers.get("content-length", "0") != "0" or request.headers.get(
            "transfer-encoding"
        ):
            return JSONResponse(
                {"detail": "Cancellation request body is not supported."}, status_code=400
            )
        try:
            parsed_id = UUID(execution_id)
            if str(parsed_id) != execution_id:
                raise ValueError("noncanonical id")
        except ValueError:
            return JSONResponse({"detail": "Execution identifier is invalid."}, status_code=400)
        try:
            cancelled = await asyncio.to_thread(runtime.cancel, parsed_id)
        except Exception as error:
            logger.warning(
                "Validation runtime cancellation failed",
                extra={"execution_id": execution_id, "exception_type": type(error).__name__},
            )
            return JSONResponse(
                {"detail": "Validation cancellation failed safely."}, status_code=503
            )
        return JSONResponse({"cancelled": cancelled}, status_code=202 if cancelled else 404)

    return app


def _validate_profile_files(request: ValidationExecutionRequest) -> None:
    if request.profile in {
        ValidationProfile.GENERATED_PROJECT_SECURITY,
        ValidationProfile.GENERATED_PROJECT_TYPECHECK,
        ValidationProfile.GENERATED_PROJECT_BUILD,
    }:
        return
    allowed_suffixes = {
        ValidationProfile.FRONTEND_MANIFEST: frozenset({"package.json"}),
        ValidationProfile.JAVASCRIPT_SYNTAX: frozenset({".js", ".jsx", ".mjs", ".cjs"}),
        ValidationProfile.TYPESCRIPT_SYNTAX: frozenset({".ts", ".tsx"}),
    }.get(request.profile)
    if allowed_suffixes is None:
        raise ValidationArchiveError("Validation profile is not allowlisted.")
    for file in request.files:
        name = Path(file.path).name.casefold()
        if request.profile == ValidationProfile.FRONTEND_MANIFEST:
            allowed = name in allowed_suffixes
        else:
            allowed = Path(name).suffix in allowed_suffixes
        if not allowed:
            raise ValidationArchiveError("Input file does not match the selected profile.")
