from __future__ import annotations

import asyncio
import hashlib
import hmac
import stat
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import SecretStr, ValidationError

from backend.app.validation.contracts import ValidationExecutionRequest, ValidationExecutionResult

_MAX_RESPONSE_BYTES = 65_536
_CHUNK_BYTES = 64 * 1024


class ValidationBrokerClientError(Exception):
    """The private broker did not return a valid bounded execution result."""


class ValidationBrokerClient:
    def __init__(
        self,
        *,
        base_url: str,
        token: SecretStr,
        timeout_seconds: float,
        max_request_bytes: int,
        max_response_bytes: int = _MAX_RESPONSE_BYTES,
        transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token.get_secret_value()
        self._timeout_seconds = timeout_seconds
        self._max_request_bytes = max_request_bytes
        self._max_response_bytes = min(max_response_bytes, _MAX_RESPONSE_BYTES)
        self._transport_factory = transport_factory

    async def execute(
        self,
        request: ValidationExecutionRequest,
        archive_path: Path,
    ) -> ValidationExecutionResult:
        try:
            archive_stat = archive_path.lstat()
        except OSError as error:
            raise ValidationBrokerClientError("Validation input is unavailable.") from error
        if not stat.S_ISREG(archive_stat.st_mode) or archive_stat.st_size > self._max_request_bytes:
            raise ValidationBrokerClientError("Validation input is outside configured bounds.")

        archive_digest = await asyncio.to_thread(self._hash_archive, archive_path)
        if not hmac.compare_digest(archive_digest, request.input_sha256):
            raise ValidationBrokerClientError("Validation input integrity check failed.")

        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/x-tar",
            "Content-Length": str(archive_stat.st_size),
            "X-Execution-ID": str(request.execution_id),
            "X-Validation-Profile": request.profile.value,
            "X-Input-SHA256": request.input_sha256,
            "X-Source-Manifest-SHA256": request.source_manifest_sha256,
        }
        try:
            async with (
                httpx.AsyncClient(
                    timeout=httpx.Timeout(self._timeout_seconds),
                    follow_redirects=False,
                    trust_env=False,
                    transport=(
                        self._transport_factory() if self._transport_factory is not None else None
                    ),
                ) as client,
                client.stream(
                    "POST",
                    f"{self._base_url}/internal/v1/validations",
                    headers=headers,
                    content=self._read_archive(archive_path),
                ) as response,
            ):
                if response.status_code != 200:
                    raise ValidationBrokerClientError(
                        "Validation broker refused or failed the execution."
                    )
                payload = bytearray()
                async for chunk in response.aiter_bytes():
                    payload.extend(chunk)
                    if len(payload) > self._max_response_bytes:
                        raise ValidationBrokerClientError(
                            "Validation broker response exceeds configured bounds."
                        )
        except ValidationBrokerClientError:
            raise
        except (httpx.HTTPError, OSError) as error:
            raise ValidationBrokerClientError("Validation broker is unavailable.") from error

        try:
            result = ValidationExecutionResult.model_validate_json(payload)
        except (ValidationError, ValueError) as error:
            raise ValidationBrokerClientError("Validation broker response is malformed.") from error
        if (
            result.execution_id != request.execution_id
            or result.profile != request.profile
            or not hmac.compare_digest(result.input_sha256, request.input_sha256)
            or not hmac.compare_digest(
                result.source_manifest_sha256, request.source_manifest_sha256
            )
        ):
            raise ValidationBrokerClientError("Validation broker response lineage is inconsistent.")
        return result

    async def cancel(self, execution_id: UUID) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(min(self._timeout_seconds, 10.0)),
                follow_redirects=False,
                trust_env=False,
                transport=(
                    self._transport_factory() if self._transport_factory is not None else None
                ),
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/validations/{execution_id}/cancel",
                    headers={"Authorization": f"Bearer {self._token}"},
                    content=b"",
                )
        except httpx.HTTPError as error:
            raise ValidationBrokerClientError("Validation broker cancellation failed.") from error
        if response.status_code not in {200, 202, 404}:
            raise ValidationBrokerClientError("Validation broker cancellation failed.")

    @staticmethod
    async def _read_archive(path: Path) -> AsyncIterator[bytes]:
        with path.open("rb") as archive:
            while chunk := await asyncio.to_thread(archive.read, _CHUNK_BYTES):
                yield chunk

    @staticmethod
    def _hash_archive(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as archive:
            while chunk := archive.read(_CHUNK_BYTES):
                digest.update(chunk)
        return digest.hexdigest()
