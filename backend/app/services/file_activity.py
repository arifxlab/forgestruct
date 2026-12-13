import base64
import binascii
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import DateTime, String, and_, cast, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import FromClause
from sqlalchemy.types import Uuid

from backend.app.models.enums import ProcessingOperationType
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.xlsx_csv_transformation import XlsxCsvTransformation
from backend.app.schemas.file_activity import FileActivityItem

ActivitySourceType = Literal[
    "registration",
    "processing_operation",
    "xlsx_csv_transformation",
]


@dataclass(frozen=True, slots=True)
class FileActivityCursor:
    created_at: datetime
    source_type: ActivitySourceType
    source_id: UUID


@dataclass(frozen=True, slots=True)
class FileActivityPage:
    items: list[FileActivityItem]
    next_cursor: str | None


class InvalidFileActivityCursor(ValueError):
    pass


_SOURCE_TYPES = {
    "registration",
    "processing_operation",
    "xlsx_csv_transformation",
}


def _encode_cursor(item: FileActivityItem) -> str:
    payload = json.dumps(
        [item.created_at.isoformat(), item.source_type, str(item.source_id)],
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> FileActivityCursor | None:
    if cursor is None:
        return None

    try:
        padded_cursor = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded_cursor.encode("ascii"))
        if base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=") != cursor:
            raise ValueError
        values = json.loads(decoded)
        if not isinstance(values, list) or len(values) != 3:
            raise ValueError
        created_at = datetime.fromisoformat(values[0])
        source_type = values[1]
        if (
            created_at.tzinfo is None
            or created_at.utcoffset() is None
            or source_type not in _SOURCE_TYPES
        ):
            raise ValueError
        return FileActivityCursor(
            created_at=created_at,
            source_type=source_type,
            source_id=UUID(values[2]),
        )
    except (
        AttributeError,
        binascii.Error,
        UnicodeDecodeError,
        ValueError,
        TypeError,
        IndexError,
    ) as error:
        raise InvalidFileActivityCursor from error


def _activity_query(file_asset_id: UUID) -> FromClause:
    registration = (
        select(
            cast(literal("registration"), String).label("source_type"),
            FileRegistrationOperation.id.label("source_id"),
            FileAsset.id.label("file_asset_id"),
            cast(FileRegistrationOperation.status, String).label("status"),
            FileRegistrationOperation.created_at.label("created_at"),
            FileRegistrationOperation.updated_at.label("updated_at"),
            FileRegistrationOperation.attempt_count.label("attempt_count"),
            FileRegistrationOperation.last_error_code.label("last_error_code"),
            cast(literal(None), String).label("operation_type"),
            FileRegistrationOperation.ingestion_batch_id.label("ingestion_batch_id"),
            cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
                "processing_operation_id"
            ),
            cast(literal(None, type_=DateTime(timezone=True)), DateTime(timezone=True)).label(
                "processing_created_at"
            ),
            cast(literal(None, type_=DateTime(timezone=True)), DateTime(timezone=True)).label(
                "processing_updated_at"
            ),
            cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label("worksheet_id"),
            cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
                "output_file_asset_id"
            ),
            cast(literal(None), String).label("transformation_identifier"),
        )
        .join(
            FileAsset,
            FileAsset.registration_operation_id == FileRegistrationOperation.id,
        )
        .where(FileAsset.id == file_asset_id)
    )

    processing = select(
        cast(literal("processing_operation"), String).label("source_type"),
        ProcessingOperation.id.label("source_id"),
        ProcessingOperation.file_asset_id.label("file_asset_id"),
        cast(ProcessingOperation.status, String).label("status"),
        ProcessingOperation.created_at.label("created_at"),
        ProcessingOperation.updated_at.label("updated_at"),
        ProcessingOperation.attempt_count.label("attempt_count"),
        ProcessingOperation.last_error_code.label("last_error_code"),
        cast(ProcessingOperation.operation_type, String).label("operation_type"),
        cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
            "ingestion_batch_id"
        ),
        cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
            "processing_operation_id"
        ),
        cast(literal(None, type_=DateTime(timezone=True)), DateTime(timezone=True)).label(
            "processing_created_at"
        ),
        cast(literal(None, type_=DateTime(timezone=True)), DateTime(timezone=True)).label(
            "processing_updated_at"
        ),
        cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label("worksheet_id"),
        cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
            "output_file_asset_id"
        ),
        cast(literal(None), String).label("transformation_identifier"),
    ).where(
        ProcessingOperation.file_asset_id == file_asset_id,
        ProcessingOperation.operation_type != ProcessingOperationType.XLSX_CSV_TRANSFORMATION,
    )

    transformation = (
        select(
            cast(literal("xlsx_csv_transformation"), String).label("source_type"),
            XlsxCsvTransformation.id.label("source_id"),
            XlsxCsvTransformation.source_file_asset_id.label("file_asset_id"),
            cast(ProcessingOperation.status, String).label("status"),
            XlsxCsvTransformation.created_at.label("created_at"),
            XlsxCsvTransformation.updated_at.label("updated_at"),
            ProcessingOperation.attempt_count.label("attempt_count"),
            ProcessingOperation.last_error_code.label("last_error_code"),
            cast(ProcessingOperation.operation_type, String).label("operation_type"),
            cast(literal(None, type_=Uuid(as_uuid=True)), Uuid(as_uuid=True)).label(
                "ingestion_batch_id"
            ),
            XlsxCsvTransformation.processing_operation_id.label("processing_operation_id"),
            ProcessingOperation.created_at.label("processing_created_at"),
            ProcessingOperation.updated_at.label("processing_updated_at"),
            XlsxCsvTransformation.worksheet_id.label("worksheet_id"),
            XlsxCsvTransformation.output_file_asset_id.label("output_file_asset_id"),
            XlsxCsvTransformation.transformation_identifier.label("transformation_identifier"),
        )
        .join(
            ProcessingOperation,
            ProcessingOperation.id == XlsxCsvTransformation.processing_operation_id,
        )
        .where(XlsxCsvTransformation.source_file_asset_id == file_asset_id)
    )

    return union_all(registration, processing, transformation).subquery("file_activity")


async def list_file_activity(
    session: AsyncSession,
    file_asset_id: UUID,
    *,
    limit: int,
    cursor: str | None = None,
) -> FileActivityPage:
    activity = _activity_query(file_asset_id)
    statement = select(activity).where(activity.c.file_asset_id == file_asset_id)
    decoded_cursor = _decode_cursor(cursor)
    if decoded_cursor is not None:
        statement = statement.where(
            or_(
                activity.c.created_at < decoded_cursor.created_at,
                and_(
                    activity.c.created_at == decoded_cursor.created_at,
                    activity.c.source_type < decoded_cursor.source_type,
                ),
                and_(
                    activity.c.created_at == decoded_cursor.created_at,
                    activity.c.source_type == decoded_cursor.source_type,
                    activity.c.source_id < decoded_cursor.source_id,
                ),
            )
        )

    statement = statement.order_by(
        activity.c.created_at.desc(),
        activity.c.source_type.desc(),
        activity.c.source_id.desc(),
    ).limit(limit + 1)
    rows = (await session.execute(statement)).mappings().all()
    has_more = len(rows) > limit
    items = [FileActivityItem(**dict(row)) for row in rows[:limit]]
    next_cursor = _encode_cursor(items[-1]) if has_more and items else None
    return FileActivityPage(items=items, next_cursor=next_cursor)
