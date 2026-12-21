"""Container health probe for a specific durable worker type."""

import argparse
import asyncio

from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import WorkerType
from backend.app.services.processing_worker_registry import worker_processes_health


async def _worker_is_available(worker_type: WorkerType) -> bool:
    settings = get_settings()
    try:
        async with AsyncSessionFactory() as session:
            diagnostics = await worker_processes_health(
                session,
                stale_after_seconds=settings.worker_stale_after_seconds,
            )
        return int(diagnostics["by_type"][worker_type.value]["active_worker_count"]) > 0
    finally:
        await dispose_database_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worker_type", choices=[worker_type.value for worker_type in WorkerType])
    arguments = parser.parse_args()
    worker_type = WorkerType(arguments.worker_type)
    if not asyncio.run(_worker_is_available(worker_type)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
