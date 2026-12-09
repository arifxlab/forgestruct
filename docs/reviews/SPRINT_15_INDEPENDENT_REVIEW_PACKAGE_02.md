# Backend Evidence I — CSV Parsing, Admission, Persistence Models, and API

This appendix documents the CSV data path before shared-worker completion. Source paths are repository-relative and link to complete current files. Full text is reproduced below for newly added parser, storage, admission, model, schema, and API code; small changes in existing files are shown as relevant diffs.

## End-to-end data flow

1. A registered file is displayed in the project-files page. `.csv` enables the extraction action, but the client extension and MIME are not trusted as input validation.
2. `POST /files/{file_asset_id}/csv-extraction` is guarded by `require_file_asset_writer`. Admission locks the file row, checks it is available and no CSV operation exists, then commits one durable `pending` `ProcessingOperation`. Duplicate admission returns `409 Conflict`.
3. The shared processing worker claims the durable operation. The CSV asset service reads the storage backend/key from the asset row, copies the original into a private temporary directory through the storage abstraction, and parses the copied bytes.
4. Parsing validates encoding, syntax, shape, and output bounds and returns an immutable result of string tuples. It neither mutates the original object nor exposes partial results.
5. The shared completion service performs a lease-fenced transaction that marks the operation completed and inserts CSV metadata and sequenced rows. Any exception rolls back status and result inserts together.
6. `GET /files/{file_asset_id}/csv-extraction` authorizes a reader and returns metadata with an ascending, exclusive sequence-number page. Before completion, no rows are returned; current lifecycle state is available from the generic operation-status API.

## Complete parser and paging implementation

`backend/app/services/csv_extraction.py`:

```python
import csv
import json
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.csv_extraction import CsvExtraction, CsvExtractionRow
from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType
from backend.app.models.processing_operation import ProcessingOperation

_CSV_FIELD_SIZE_LIMIT_LOCK = threading.Lock()


class CsvExtractionError(Exception):
    """Base exception for CSV extraction failures."""


class CsvUnsupportedEncodingError(CsvExtractionError):
    """Raised when input is not valid UTF-8, optionally preceded by a BOM."""


class CsvMalformedError(CsvExtractionError):
    """Raised when input does not follow the supported comma CSV syntax."""


class CsvResourceLimitError(CsvExtractionError):
    """Raised when a configured CSV processing limit is exceeded."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class CsvExtractionNotFoundError(CsvExtractionError):
    """Raised when no CSV extraction operation exists for the requested file."""


class CsvExtractionNotReadyError(CsvExtractionError):
    """Raised when a CSV extraction has not successfully completed."""


@dataclass(frozen=True, slots=True)
class CsvExtractionResult:
    encoding: str
    delimiter: str
    rows: tuple[tuple[str, ...], ...]
    row_count: int
    column_count: int


@dataclass(frozen=True, slots=True)
class CsvExtractionPage:
    extraction: CsvExtraction
    rows: tuple[CsvExtractionRow, ...]
    next_after_sequence: int | None


async def get_csv_extraction_page(
    session: AsyncSession,
    file_asset_id: UUID,
    limit: int,
    after_sequence: int,
) -> CsvExtractionPage:
    """Fetch one bounded, ascending keyset page after successful completion."""

    statement = (
        select(ProcessingOperation, CsvExtraction, CsvExtractionRow)
        .select_from(ProcessingOperation)
        .outerjoin(
            CsvExtraction,
            CsvExtraction.processing_operation_id == ProcessingOperation.id,
        )
        .outerjoin(
            CsvExtractionRow,
            and_(
                CsvExtractionRow.extraction_id == CsvExtraction.id,
                CsvExtractionRow.sequence_number > after_sequence,
            ),
        )
        .where(
            ProcessingOperation.file_asset_id == file_asset_id,
            ProcessingOperation.operation_type == ProcessingOperationType.CSV_EXTRACTION,
        )
        .order_by(CsvExtractionRow.sequence_number.asc())
        .limit(limit + 1)
    )
    records = (await session.execute(statement)).all()
    if not records:
        raise CsvExtractionNotFoundError("CSV extraction was not found for this file asset.")

    operation, extraction, _ = records[0]
    if operation.status != ProcessingOperationStatus.COMPLETED or extraction is None:
        raise CsvExtractionNotReadyError("CSV extraction has not completed successfully.")

    rows = tuple(row for _, _, row in records if row is not None)
    has_more = len(rows) > limit
    items = rows[:limit]
    next_after_sequence = items[-1].sequence_number if has_more and items else None
    return CsvExtractionPage(
        extraction=extraction,
        rows=items,
        next_after_sequence=next_after_sequence,
    )


def parse_csv(path: Path, settings: Settings | None = None) -> CsvExtractionResult:
    """Parse bounded UTF-8 comma CSV without inferring or coercing cell values."""

    effective_settings = settings or get_settings()
    input_size = path.stat().st_size
    if input_size > effective_settings.processing_csv_max_input_bytes:
        raise CsvResourceLimitError(
            "CSV_INPUT_LIMIT_EXCEEDED",
            "CSV input exceeds the configured size limit.",
        )

    deadline = time.monotonic() + effective_settings.processing_csv_timeout_seconds
    rows: list[tuple[str, ...]] = []
    total_cells = 0
    column_count = 0
    persisted_output_bytes = 0

    def check_deadline() -> None:
        if time.monotonic() > deadline:
            raise CsvResourceLimitError(
                "CSV_PROCESSING_TIMEOUT",
                "CSV processing exceeded the configured time limit.",
            )

    with _CSV_FIELD_SIZE_LIMIT_LOCK:
        previous_field_size_limit = csv.field_size_limit()
        csv.field_size_limit(min(effective_settings.processing_csv_max_input_bytes, sys.maxsize))
        try:
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as source:
                    reader = csv.reader(source, delimiter=",", strict=True)
                    for parsed_row in reader:
                        check_deadline()
                        if len(rows) >= effective_settings.processing_csv_max_rows:
                            raise CsvResourceLimitError(
                                "CSV_ROW_LIMIT_EXCEEDED",
                                "CSV input exceeds the configured row limit.",
                            )
                        if len(parsed_row) > effective_settings.processing_csv_max_columns:
                            raise CsvResourceLimitError(
                                "CSV_COLUMN_LIMIT_EXCEEDED",
                                "CSV input exceeds the configured column limit.",
                            )
                        total_cells += len(parsed_row)
                        if total_cells > effective_settings.processing_csv_max_cells:
                            raise CsvResourceLimitError(
                                "CSV_CELL_COUNT_LIMIT_EXCEEDED",
                                "CSV input exceeds the configured cell count limit.",
                            )
                        for cell in parsed_row:
                            if "\x00" in cell:
                                raise CsvMalformedError(
                                    "CSV contains an unsupported null character."
                                )
                            if (
                                len(cell.encode("utf-8"))
                                > effective_settings.processing_csv_max_cell_bytes
                            ):
                                raise CsvResourceLimitError(
                                    "CSV_CELL_SIZE_LIMIT_EXCEEDED",
                                    "CSV input exceeds the configured cell size limit.",
                                )

                        row = tuple(parsed_row)
                        persisted_output_bytes += len(
                            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode(
                                "utf-8"
                            )
                        )
                        if (
                            persisted_output_bytes
                            > effective_settings.processing_csv_max_output_bytes
                        ):
                            raise CsvResourceLimitError(
                                "CSV_OUTPUT_LIMIT_EXCEEDED",
                                "CSV extraction exceeds the configured output size limit.",
                            )
                        rows.append(row)
                        column_count = max(column_count, len(row))
                    check_deadline()
            except UnicodeDecodeError:
                raise CsvUnsupportedEncodingError("CSV input is not valid UTF-8.") from None
            except csv.Error:
                raise CsvMalformedError("CSV input is malformed.") from None
        finally:
            csv.field_size_limit(previous_field_size_limit)

    return CsvExtractionResult(
        encoding="utf-8",
        delimiter=",",
        rows=tuple(rows),
        row_count=len(rows),
        column_count=column_count,
    )
```

## Complete storage-abstraction read

`backend/app/services/csv_asset_extraction.py`:

```python
import asyncio
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.models.enums import FileAssetStatus
from backend.app.models.file_asset import FileAsset
from backend.app.services.csv_extraction import (
    CsvExtractionResult,
    CsvResourceLimitError,
    parse_csv,
)
from backend.app.services.pdf_asset_extraction import (
    FileAssetNotAvailableError,
    FileAssetNotFoundError,
)
from backend.app.storage.factory import create_storage_backend_for


async def _await_without_abandoning[T](task: asyncio.Task[T]) -> T:
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        with suppress(BaseException):
            task.result()
        raise


async def extract_file_asset_csv(
    session: AsyncSession,
    file_asset_id: UUID,
    settings: Settings | None = None,
) -> CsvExtractionResult:
    """Parse a bounded CSV from a temporary copy of an available immutable asset."""

    async with session.begin():
        asset = await session.scalar(select(FileAsset).where(FileAsset.id == file_asset_id))

        if asset is None:
            raise FileAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")

        if asset.status != FileAssetStatus.AVAILABLE:
            raise FileAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

        storage_backend_name = asset.storage_backend
        storage_key = asset.storage_key
        asset_size_bytes = asset.size_bytes

    effective_settings = settings or get_settings()
    if asset_size_bytes > effective_settings.processing_csv_max_input_bytes:
        raise CsvResourceLimitError(
            "CSV_INPUT_LIMIT_EXCEEDED",
            "CSV input exceeds the configured size limit.",
        )

    storage = create_storage_backend_for(storage_backend_name, effective_settings)
    with tempfile.TemporaryDirectory(prefix="forgestruct-csv-input-") as temporary_directory:
        temporary_csv = Path(temporary_directory) / "asset.csv"
        copy_task = asyncio.create_task(storage.copy_to(storage_key, temporary_csv))
        await _await_without_abandoning(copy_task)

        if temporary_csv.stat().st_size > effective_settings.processing_csv_max_input_bytes:
            raise CsvResourceLimitError(
                "CSV_INPUT_LIMIT_EXCEEDED",
                "CSV input exceeds the configured size limit.",
            )

        parse_task = asyncio.create_task(
            asyncio.to_thread(parse_csv, temporary_csv, effective_settings)
        )
        result = await _await_without_abandoning(parse_task)

    return result
```

## Complete durable admission service

`backend/app/services/csv_extraction_admission.py`:

```python
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation


class CsvExtractionAdmissionError(Exception):
    """Base exception for CSV extraction admission failures."""


class CsvAssetNotFoundError(CsvExtractionAdmissionError):
    """Raised when the requested file asset does not exist."""


class CsvAssetNotAvailableError(CsvExtractionAdmissionError):
    """Raised when the requested file asset is not available."""


class CsvExtractionAlreadyExistsError(CsvExtractionAdmissionError):
    """Raised when a CSV extraction operation or result already exists."""


async def admit_csv_extraction(
    session: AsyncSession,
    file_asset_id: UUID,
) -> ProcessingOperation:
    """Persist one CSV extraction operation for an available file asset."""

    if session.in_transaction():
        raise RuntimeError(
            "CSV extraction admission requires a session without an active transaction."
        )

    async with session.begin():
        asset = await session.scalar(
            select(FileAsset).where(FileAsset.id == file_asset_id).with_for_update()
        )
        if asset is None:
            raise CsvAssetNotFoundError(f"File asset '{file_asset_id}' does not exist.")
        if asset.status != FileAssetStatus.AVAILABLE:
            raise CsvAssetNotAvailableError(
                f"File asset '{file_asset_id}' is not available for extraction."
            )

        existing_operation = await session.scalar(
            select(ProcessingOperation.id).where(
                ProcessingOperation.file_asset_id == file_asset_id,
                ProcessingOperation.operation_type == ProcessingOperationType.CSV_EXTRACTION,
            )
        )
        if existing_operation is not None:
            raise CsvExtractionAlreadyExistsError(
                f"File asset '{file_asset_id}' already has a CSV extraction."
            )

        operation = ProcessingOperation(
            file_asset_id=file_asset_id,
            operation_type=ProcessingOperationType.CSV_EXTRACTION,
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()

    return operation
```

## Complete CSV extraction models

`backend/app/models/csv_extraction.py`:

```python
from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base
from backend.app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from backend.app.models.file_asset import FileAsset


class CsvExtraction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Metadata for one atomically persisted CSV extraction."""

    __tablename__ = "csv_extractions"

    __table_args__ = (
        CheckConstraint("row_count >= 0", name="row_count_non_negative"),
        CheckConstraint("column_count >= 0", name="column_count_non_negative"),
        CheckConstraint("length(encoding) > 0", name="encoding_not_empty"),
        CheckConstraint("length(delimiter) = 1", name="delimiter_single_character"),
        UniqueConstraint("file_asset_id", name="uq_csv_extractions_file_asset_id"),
        UniqueConstraint(
            "processing_operation_id",
            name="uq_csv_extractions_processing_operation_id",
        ),
    )

    file_asset_id: Mapped[UUID] = mapped_column(
        ForeignKey("file_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    processing_operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("processing_operations.id", ondelete="CASCADE"),
        nullable=False,
    )
    encoding: Mapped[str] = mapped_column(String(32), nullable=False)
    delimiter: Mapped[str] = mapped_column(String(1), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)

    file_asset: Mapped[FileAsset] = relationship(
        "FileAsset",
        back_populates="csv_extraction",
    )
    rows: Mapped[list[CsvExtractionRow]] = relationship(
        "CsvExtractionRow",
        back_populates="extraction",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CsvExtractionRow.sequence_number",
    )


class CsvExtractionRow(UUIDPrimaryKeyMixin, Base):
    """One ordered CSV record with its parsed cells retained as strings."""

    __tablename__ = "csv_extraction_rows"

    __table_args__ = (
        CheckConstraint("sequence_number > 0", name="sequence_number_positive"),
        UniqueConstraint(
            "extraction_id",
            "sequence_number",
            name="uq_csv_extraction_rows_extraction_sequence",
        ),
    )

    extraction_id: Mapped[UUID] = mapped_column(
        ForeignKey("csv_extractions.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    cells: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    extraction: Mapped[CsvExtraction] = relationship(
        "CsvExtraction",
        back_populates="rows",
    )
```

`backend/app/models/file_asset.py` adds the corresponding one-to-one `csv_extraction` relationship with `cascade="all, delete-orphan"` and `passive_deletes=True`. `backend/app/models/enums.py` adds `ProcessingOperationType.CSV_EXTRACTION = "csv_extraction"`; `backend/app/models/__init__.py` imports and exports `CsvExtraction` and `CsvExtractionRow`; `alembic/env.py` imports the model so Alembic metadata includes its tables.

## Complete request/response schemas

`backend/app/schemas/csv_extraction.py`:

```python
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from backend.app.models.enums import ProcessingOperationStatus, ProcessingOperationType


class CsvExtractionOperationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_asset_id: UUID
    operation_type: ProcessingOperationType
    status: ProcessingOperationStatus
    attempt_count: int
    last_error_code: str | None
    created_at: datetime
    updated_at: datetime


class CsvExtractionRowResponse(BaseModel):
    sequence_number: int
    cells: list[str]


class CsvExtractionPageResponse(BaseModel):
    id: UUID
    file_asset_id: UUID
    encoding: str
    delimiter: str
    row_count: int
    column_count: int
    items: list[CsvExtractionRowResponse]
    limit: int
    next_after_sequence: int | None
```

The OpenAPI-generated browser contract is in `apps/web/src/api/generated/schema.d.ts` (diff in package 04). Request shapes are `POST /files/{file_asset_id}/csv-extraction` with no body and `GET /files/{file_asset_id}/csv-extraction?limit=100&after_sequence=0`, with `limit` constrained to `1..500` and `after_sequence` constrained to `0..2_147_483_647`. A successful admission returns `202` and the existing operation fields. Results return metadata and `items: [{sequence_number, cells: string[]}]`.

## Complete CSV API implementation and authorization

`backend/app/api/csv_extraction.py`:

```python
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_file_asset_reader, require_file_asset_writer
from backend.app.db.session import get_db_session
from backend.app.schemas.csv_extraction import (
    CsvExtractionOperationResponse,
    CsvExtractionPageResponse,
    CsvExtractionRowResponse,
)
from backend.app.services.csv_extraction import (
    CsvExtractionNotFoundError,
    CsvExtractionNotReadyError,
    get_csv_extraction_page,
)
from backend.app.services.csv_extraction_admission import (
    CsvAssetNotAvailableError,
    CsvAssetNotFoundError,
    CsvExtractionAlreadyExistsError,
    admit_csv_extraction,
)

router = APIRouter(tags=["CSV Extraction"])


@router.post(
    "/{file_asset_id}/csv-extraction",
    response_model=CsvExtractionOperationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_file_asset_writer)],
)
async def extract_file_asset_csv_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CsvExtractionOperationResponse:
    """Admit a durable CSV extraction operation for an available asset."""

    try:
        operation = await admit_csv_extraction(session, file_asset_id)
    except CsvAssetNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File asset not found.",
        ) from None
    except (
        CsvAssetNotAvailableError,
        CsvExtractionAlreadyExistsError,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The CSV extraction request conflicts with the current file state.",
        ) from None

    return CsvExtractionOperationResponse.model_validate(operation)


@router.get(
    "/{file_asset_id}/csv-extraction",
    response_model=CsvExtractionPageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_file_asset_reader)],
)
async def get_file_asset_csv_extraction_endpoint(
    file_asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    after_sequence: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> CsvExtractionPageResponse:
    """Return ordered CSV records using bounded exclusive keyset pagination."""

    try:
        page = await get_csv_extraction_page(
            session,
            file_asset_id,
            limit,
            after_sequence,
        )
    except CsvExtractionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="CSV extraction not found for this file asset.",
        ) from None
    except CsvExtractionNotReadyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="CSV extraction has not completed successfully.",
        ) from None

    extraction = page.extraction
    return CsvExtractionPageResponse(
        id=extraction.id,
        file_asset_id=extraction.file_asset_id,
        encoding=extraction.encoding,
        delimiter=extraction.delimiter,
        row_count=extraction.row_count,
        column_count=extraction.column_count,
        items=[CsvExtractionRowResponse.model_validate(row) for row in page.rows],
        limit=limit,
        next_after_sequence=page.next_after_sequence,
    )
```

Authorization is the existing membership-derived file guard in `backend/app/core/authorization.py`: `_asset_role` joins `FileAsset → Project → WorkspaceMembership` on the authenticated user; missing and non-member file IDs both raise the common `_not_found()` 404. `require_file_asset_reader` permits owner/admin/member/viewer roles. `require_file_asset_writer` uses the same ancestry and rejects viewer role. The API declares those guards on the GET and POST routes respectively; UI role checks are not the security boundary.

## CSV safety configuration and related existing-file diff

`backend/app/core/config.py` adds these defaults:

```python
# CSV processing safety
processing_csv_max_input_bytes: int = Field(default=104857600, gt=0)
processing_csv_max_rows: int = Field(default=100000, gt=0)
processing_csv_max_columns: int = Field(default=10000, gt=0)
processing_csv_max_cells: int = Field(default=1000000, gt=0)
processing_csv_max_cell_bytes: int = Field(default=1048576, gt=0)
processing_csv_max_output_bytes: int = Field(default=20971520, gt=0)
processing_csv_timeout_seconds: float = Field(
    default=120.0,
    gt=0.0,
    allow_inf_nan=False,
)
```

The defaults mean 100 MiB input, 100,000 records, 10,000 maximum fields in a record, one million total cells, 1 MiB per UTF-8 cell, 20 MiB of serialized row JSON, and a 120 second cooperative parser deadline. All are independently configurable positive values.

## Verification scope for this appendix

Parser, storage-copy, and paging unit tests passed (included in package 05). API authorization/results tests are present but could not reach fixture setup because PostgreSQL refused connections; see package 01. Static checks do not prove live database behavior.