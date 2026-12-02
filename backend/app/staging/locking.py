import hashlib

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LOCK_NAMESPACE = "forgestruct:staging:"


def staging_lock_id(staging_key: str) -> int:
    """Derive a stable signed 64-bit PostgreSQL advisory-lock identifier."""

    if not isinstance(staging_key, str) or not staging_key.strip():
        raise ValueError("Staging key must be a non-empty string.")

    lock_identity = f"{_LOCK_NAMESPACE}{staging_key}".encode()
    digest = hashlib.sha256(lock_identity).digest()

    return int.from_bytes(
        digest[:8],
        byteorder="big",
        signed=True,
    )


async def acquire_staging_lock(
    session: AsyncSession,
    staging_key: str,
) -> None:
    """Acquire a transaction-scoped lock for a staging object.

    PostgreSQL releases this lock automatically when the transaction ends.
    Every component coordinating staging lifecycle operations must use this
    same identifier derivation.
    """

    lock_id = staging_lock_id(staging_key)

    await session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_id)"),
        {"lock_id": lock_id},
    )
