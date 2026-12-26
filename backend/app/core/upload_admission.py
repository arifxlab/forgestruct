"""Admission control that runs before an upload's body is read."""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from backend.app.core.authorization import require_project_writer
from backend.app.models.enums import WorkspaceRole

_RETRY_AFTER_SECONDS = 30


class UploadSlots:
    """Bound how many uploads this process spools to temporary storage at once."""

    def __init__(self, limit: int, *, wait_seconds: float = 15) -> None:
        self._slots = asyncio.Semaphore(limit)
        self._wait_seconds = wait_seconds

    @asynccontextmanager
    async def hold(self) -> AsyncIterator[None]:
        """Hold one slot, waiting briefly for a busy one before refusing the upload."""

        try:
            async with asyncio.timeout(self._wait_seconds):
                await self._slots.acquire()
        except TimeoutError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Too many uploads are in progress.",
                headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
            ) from None
        try:
            yield
        finally:
            self._slots.release()


async def _authorize_upload(
    _role: Annotated[WorkspaceRole, Depends(require_project_writer)],
) -> None:
    """Declare what an upload must satisfy before its body is read."""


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

            slots: UploadSlots = request.app.state.upload_slots
            async with slots.hold():
                return await handle_upload(request)

        return authorize_then_handle
