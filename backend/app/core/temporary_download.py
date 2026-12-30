"""Send a file from a temporary directory that lives exactly as long as the response."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from starlette.responses import FileResponse
from starlette.types import Receive, Scope, Send


class TemporaryFileResponse(FileResponse):
    """Delete the directory however sending ends: completed, failed, cancelled or disconnected.

    A background task is not enough, because it does not run when sending raises.
    """

    def __init__(self, path: Path, *, directory: TemporaryDirectory[str], **options: Any) -> None:
        super().__init__(path, **options)
        self._directory = directory

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._directory.cleanup()
