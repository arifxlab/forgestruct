"""Client for the ClamAV daemon, using only its documented INSTREAM, PING and VERSION commands."""

import asyncio
import hashlib
import struct
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from backend.app.scanning.protocols import (
    MalwareScanIncompleteError,
    MalwareScannerUnavailableError,
    MalwareScanReport,
)

_CHUNK_BYTES = 256 * 1024
_MAX_REPLY_BYTES = 4096
_LIMIT_SIGNATURE_PREFIX = "Heuristics.Limits.Exceeded"
_CLEAN_REPLY = "stream: OK"


class ClamdScanner:
    """Stream files to clamd, so the scanner needs no access to the storage volumes."""

    def __init__(self, host: str, port: int, *, max_bytes: int, timeout_seconds: float) -> None:
        self._host = host
        self._port = port
        self._max_bytes = max_bytes
        self._timeout = timeout_seconds

    async def check(self) -> str:
        try:
            async with asyncio.timeout(self._timeout), self._connection() as (reader, writer):
                writer.write(b"zVERSION\0")
                await writer.drain()
                engine = await self._read_reply(reader)
        except (OSError, TimeoutError) as error:
            raise MalwareScannerUnavailableError("The malware scanner is unavailable.") from error
        if not engine.startswith("ClamAV "):
            raise MalwareScannerUnavailableError("The malware scanner gave an unexpected version.")
        # "ClamAV <engine>/<signature version>/<signature date>"; without signatures it finds
        # nothing, and would otherwise report every file as clean.
        if engine.count("/") < 2:
            raise MalwareScannerUnavailableError("The malware scanner has no signatures loaded.")
        return engine[:150]

    async def scan(self, path: Path) -> MalwareScanReport:
        if (await asyncio.to_thread(path.stat)).st_size > self._max_bytes:
            raise MalwareScanIncompleteError("The file exceeds the configured scan limit.")
        engine = await self.check()
        digest = hashlib.sha256()
        try:
            async with asyncio.timeout(self._timeout), self._connection() as (reader, writer):
                # clamd closes the stream early when it exceeds a limit. Its reply says so, and is
                # still readable after the failed write.
                with suppress(ConnectionError):
                    await self._send_file(path, writer, digest)
                reply = await self._read_reply(reader)
        except (OSError, TimeoutError) as error:
            raise MalwareScannerUnavailableError("The malware scanner is unavailable.") from error
        return self._interpret(reply, engine, digest.hexdigest())

    @staticmethod
    async def _send_file(path: Path, writer: asyncio.StreamWriter, digest: "hashlib._Hash") -> None:
        writer.write(b"zINSTREAM\0")
        source = await asyncio.to_thread(path.open, "rb")
        try:
            while chunk := await asyncio.to_thread(source.read, _CHUNK_BYTES):
                digest.update(chunk)
                writer.write(struct.pack("!L", len(chunk)) + chunk)
                await writer.drain()
        finally:
            source.close()
        writer.write(struct.pack("!L", 0))
        await writer.drain()

    @staticmethod
    def _interpret(reply: str, engine: str, sha256: str) -> MalwareScanReport:
        """Accept only the exact clean reply; anything unknown is never treated as clean."""

        if reply == _CLEAN_REPLY:
            return MalwareScanReport(False, engine, None, sha256)
        if reply.startswith("stream: ") and reply.endswith(" FOUND"):
            signature = reply[len("stream: ") : -len(" FOUND")].strip()
            if signature.startswith(_LIMIT_SIGNATURE_PREFIX):
                raise MalwareScanIncompleteError("The file exceeds a limit of the malware scanner.")
            return MalwareScanReport(True, engine, signature[:255], sha256)
        if "size limit exceeded" in reply:
            raise MalwareScanIncompleteError("The file exceeds the scanner's stream limit.")
        if not reply:
            raise MalwareScannerUnavailableError("The malware scanner closed the connection.")
        raise MalwareScanIncompleteError("The malware scanner could not examine the file.")

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncGenerator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
        reader, writer = await asyncio.open_connection(
            self._host, self._port, limit=_MAX_REPLY_BYTES
        )
        try:
            yield reader, writer
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    @staticmethod
    async def _read_reply(reader: asyncio.StreamReader) -> str:
        try:
            raw = await reader.readuntil(b"\0")
        except asyncio.IncompleteReadError as error:
            raw = error.partial
        except asyncio.LimitOverrunError:
            return "unexpectedly long reply"
        return raw.rstrip(b"\0\n").decode("utf-8", errors="replace").strip()
