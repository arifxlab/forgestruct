"""Admission control that runs before an upload's body is read."""

from collections.abc import Callable, Coroutine
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import gettempdir
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from backend.app.core.authorization import require_project_writer
from backend.app.core.config import Settings, get_settings
from backend.app.core.disk_capacity import is_disk_full_error, require_free_space
from backend.app.core.exceptions import insufficient_storage
from backend.app.core.rate_limit import identify_request
from backend.app.core.transfer_admission import (
    RETRY_AFTER_SECONDS,
    TransferSlots,
    TransferSlotsBusyError,
)
from backend.app.filesystem_gates import run_blocking_to_completion
from backend.app.models.enums import WorkspaceRole


async def _authorize_upload(
    settings: Annotated[Settings, Depends(get_settings)],
    _role: Annotated[WorkspaceRole, Depends(require_project_writer)],
) -> None:
    """Declare what an upload must satisfy before its body is read. Only solved, never called."""


def _require_upload_space(settings: Settings, declared_bytes: int) -> None:
    """Refuse an upload that the spool or the staging volume has no room for."""

    require_free_space(
        gettempdir(),
        needed_bytes=declared_bytes,
        reserve_bytes=settings.temporary_min_free_bytes,
    )
    require_free_space(
        Path(settings.staging_local_path),
        needed_bytes=declared_bytes,
        reserve_bytes=settings.storage_min_free_bytes,
    )


class ProjectUploadRoute(APIRoute):
    """Authorize a project upload and reserve its slot before reading its body.

    FastAPI parses a multipart body before it resolves dependencies, so without this
    route an unauthenticated caller could spool a full-size upload to disk. The route's
    own dependencies still run afterwards, which rechecks access once the body arrives.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle_upload = super().get_route_handler()
        authorization = get_dependant(path=self.path_format, call=_authorize_upload)

        async def authorize_then_handle(request: Request) -> Response:
            async with AsyncExitStack() as exit_stack:
                solved = await solve_dependencies(
                    request=request,
                    dependant=authorization,
                    dependency_overrides_provider=request.app,
                    async_exit_stack=exit_stack,
                    embed_body_fields=False,
                )
            if solved.errors:
                raise RequestValidationError(solved.errors)

            slots: TransferSlots = request.app.state.upload_slots
            settings: Settings = solved.values["settings"]
            # The body limit has already refused a malformed or oversized length. A client that
            # declares none may send as much as the limit allows.
            declared = request.headers.get("content-length")
            declared_bytes = int(declared) if declared else settings.max_upload_size_bytes
            try:
                async with slots.hold(identify_request(request.scope).key):
                    await run_blocking_to_completion(
                        _require_upload_space, settings, declared_bytes
                    )
                    return await handle_upload(request)
            except TransferSlotsBusyError:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Too many uploads are in progress.",
                    headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
                ) from None
            except Exception as error:
                # FastAPI reports any failure to spool the body as 400, also a full disk.
                if is_disk_full_error(error):
                    raise insufficient_storage(error) from error
                raise

        return authorize_then_handle
