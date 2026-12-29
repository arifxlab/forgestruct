"""Identify the format of already registered files and scan them for malware."""

import argparse
import asyncio
from uuid import UUID


async def run(*, limit: int, after_id: UUID | None) -> int:
    from backend.app.core.config import get_settings
    from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
    from backend.app.scanning.factory import create_malware_scanner
    from backend.app.scanning.protocols import MalwareScannerUnavailableError
    from backend.app.services.file_inspection_backfill import inspect_registered_files
    from backend.app.storage.factory import create_storage_backend

    settings = get_settings()
    scanner = create_malware_scanner(settings)
    if scanner is None:
        print("Malware scanning is disabled; only file formats are identified.")
    try:
        result = await inspect_registered_files(
            AsyncSessionFactory,
            create_storage_backend(settings),
            scanner,
            settings,
            limit=limit,
            after_id=after_id,
        )
    except MalwareScannerUnavailableError as error:
        print(f"Stopped: {error} Files inspected before this are saved; run the command again.")
        return 2
    finally:
        await dispose_database_engine()
    print(f"Files inspected: {result.inspected}")
    print(f"Files quarantined: {result.quarantined}")
    print(f"Files that could not be inspected: {result.failed}")
    if result.inspected + result.failed == limit:
        print(f"More files may remain; continue with --after-id {result.last_id}")
    return int(result.failed > 0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=500, help="Most files to inspect in this run.")
    parser.add_argument("--after-id", type=UUID, help="Continue after this file id.")
    arguments = parser.parse_args()
    if not 1 <= arguments.limit <= 100_000:
        parser.error("--limit must be between 1 and 100000.")
    raise SystemExit(asyncio.run(run(limit=arguments.limit, after_id=arguments.after_id)))


if __name__ == "__main__":
    main()
