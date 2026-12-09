# Sprint 14 Independent Review Package — 2 of 5

## Backend source

The following are complete file contents captured from the working tree. `backend/app/core/authorization.py` and `backend/app/core/auth.py` are included because the endpoint depends on their membership-derived file access and authenticated database session; neither module was modified for Sprint 14.

### `backend/app/main.py` — complete modified file

```python
from fastapi import FastAPI

import backend.app.models.processing_operation  # noqa: F401
import backend.app.models.user  # noqa: F401
import backend.app.models.workspace  # noqa: F401
import backend.app.models.workspace_membership  # noqa: F401
from backend.app.api.auth import router as auth_router
from backend.app.api.docx_extraction import router as docx_extraction_router
from backend.app.api.file_activity import router as file_activity_router
from backend.app.api.file_registration import router as file_registration_router
from backend.app.api.health import router as health_router
from backend.app.api.pdf_extraction import router as pdf_extraction_router
from backend.app.api.processing_operations import router as processing_operations_router
from backend.app.api.project_files import router as project_files_router
from backend.app.api.workspace_catalog import router as workspace_catalog_router
from backend.app.api.workspace_memberships import router as workspace_memberships_router
from backend.app.api.xlsx_csv_transformation import router as xlsx_csv_transformation_router
from backend.app.api.xlsx_extraction import router as xlsx_extraction_router
from backend.app.core.exceptions import register_exception_handlers
from backend.app.core.lifespan import lifespan
from backend.app.core.request_context import RequestContextMiddleware

app = FastAPI(
    title="ForgeStruct API",
    description="Universal File Intelligence and Transformation Platform",
    version="0.1.0",
    lifespan=lifespan,
)

register_exception_handlers(app)

app.add_middleware(RequestContextMiddleware)

app.include_router(
    health_router,
    prefix="/health",
)

app.include_router(auth_router, prefix="/auth")
app.include_router(workspace_catalog_router, prefix="/workspaces")
app.include_router(workspace_memberships_router, prefix="/workspaces")

app.include_router(file_registration_router)
app.include_router(project_files_router)
app.include_router(file_activity_router, prefix="/files")

app.include_router(
    pdf_extraction_router,
    prefix="/files",
)

app.include_router(
    docx_extraction_router,
    prefix="/files",
)

app.include_router(
    xlsx_extraction_router,
    prefix="/files",
)

app.include_router(
    xlsx_csv_transformation_router,
    prefix="/files",
)

app.include_router(
    processing_operations_router,
    prefix="/processing-operations",
)
```

### `backend/app/core/auth.py` — complete authorization/session dependency module

```python
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.models.user import User

password_hash = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH = password_hash.hash("dummy credential verification only")
_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z"
)
bearer_scheme = HTTPBearer(auto_error=False)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if len(normalized) > 320 or not _EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("A valid email address is required.")
    return normalized


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 1024:
        raise ValueError("Password must contain between 12 and 1024 characters.")
    return password_hash.hash(password)


def verify_password(password: str, encoded_hash: str | None) -> bool:
    candidate_hash = encoded_hash or _DUMMY_PASSWORD_HASH
    try:
        verified = password_hash.verify(password, candidate_hash)
        return bool(encoded_hash) and verified
    except Exception:
        return False


def _signing_key(settings: Settings) -> str:
    key = settings.jwt_signing_key or settings.secret_key
    return key.get_secret_value()


def create_access_token(user_id: UUID, settings: Settings | None = None) -> str:
    effective_settings = settings or get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=effective_settings.access_token_expire_minutes)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": effective_settings.auth_token_issuer,
            "iat": now,
            "exp": expires_at,
            "token_type": "access",
        },
        _signing_key(effective_settings),
        algorithm="HS256",
    )


def decode_access_token(token: str, settings: Settings | None = None) -> UUID | None:
    effective_settings = settings or get_settings()
    if not token or len(token) > 8192:
        return None
    try:
        claims = jwt.decode(
            token,
            _signing_key(effective_settings),
            algorithms=["HS256"],
            issuer=effective_settings.auth_token_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "token_type"]},
        )
        if claims.get("token_type") != "access":
            return None
        return UUID(str(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        return None


async def get_auth_db_session() -> AsyncIterator[AsyncSession]:
    """Use a separate read session so auth checks do not start service transactions."""

    async with AsyncSessionFactory() as session:
        yield session


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if credentials is None:
        raise _unauthorized()
    user_id = decode_access_token(credentials.credentials, settings)
    if user_id is None:
        raise _unauthorized()
    user = await session.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if user is None:
        raise _unauthorized()
    return user
```

### `backend/app/core/authorization.py` — complete membership authorization module

```python
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session, get_current_user
from backend.app.core.request_context import set_log_context
from backend.app.models.enums import WorkspaceRole
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.models.user import User
from backend.app.models.workspace_membership import WorkspaceMembership


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found.",
    )


def _forbidden() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to perform this action.",
    )


def _check_read(role: WorkspaceRole) -> None:
    if role not in {
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
        WorkspaceRole.MEMBER,
        WorkspaceRole.VIEWER,
    }:
        raise _forbidden()


def _check_write(role: WorkspaceRole) -> None:
    if role == WorkspaceRole.VIEWER:
        raise _forbidden()


async def _project_role(
    project_id: UUID,
    user: User,
    session: AsyncSession,
) -> tuple[UUID, WorkspaceRole]:
    row = (
        await session.execute(
            select(Project.workspace_id, WorkspaceMembership.role)
            .join(
                WorkspaceMembership,
                WorkspaceMembership.workspace_id == Project.workspace_id,
            )
            .where(Project.id == project_id, WorkspaceMembership.user_id == user.id)
        )
    ).one_or_none()
    if row is None:
        raise _not_found()
    workspace_id, role = row
    set_log_context(workspace_id=str(workspace_id), project_id=str(project_id))
    return workspace_id, role


async def require_project_reader(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, role = await _project_role(project_id, user, session)
    _check_read(role)
    return role


async def require_project_writer(
    project_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, role = await _project_role(project_id, user, session)
    _check_write(role)
    return role


async def require_workspace_reader(
    workspace_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    role = await session.scalar(
        select(WorkspaceMembership.role).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
    )
    if role is None:
        raise _not_found()
    set_log_context(workspace_id=str(workspace_id))
    _check_read(role)
    return role


async def _asset_role(
    file_asset_id: UUID,
    user: User,
    session: AsyncSession,
) -> tuple[UUID, UUID, WorkspaceRole]:
    row = (
        await session.execute(
            select(FileAsset.project_id, Project.workspace_id, WorkspaceMembership.role)
            .join(Project, Project.id == FileAsset.project_id)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Project.workspace_id)
            .where(FileAsset.id == file_asset_id, WorkspaceMembership.user_id == user.id)
        )
    ).one_or_none()
    if row is None:
        raise _not_found()
    project_id, workspace_id, role = row
    set_log_context(
        workspace_id=str(workspace_id),
        project_id=str(project_id),
        file_asset_id=str(file_asset_id),
    )
    return project_id, workspace_id, role


async def require_file_asset_reader(
    file_asset_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, _, role = await _asset_role(file_asset_id, user, session)
    _check_read(role)
    return role


async def require_file_asset_writer(
    file_asset_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    _, _, role = await _asset_role(file_asset_id, user, session)
    _check_write(role)
    return role


async def require_processing_operation_reader(
    operation_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    row = (
        await session.execute(
            select(
                ProcessingOperation.file_asset_id,
                FileAsset.project_id,
                Project.workspace_id,
                WorkspaceMembership.role,
            )
            .join(FileAsset, FileAsset.id == ProcessingOperation.file_asset_id)
            .join(Project, Project.id == FileAsset.project_id)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Project.workspace_id)
            .where(
                ProcessingOperation.id == operation_id,
                WorkspaceMembership.user_id == user.id,
            )
        )
    ).one_or_none()
    if row is None:
        raise _not_found()
    file_asset_id, project_id, workspace_id, role = row
    set_log_context(
        workspace_id=str(workspace_id),
        project_id=str(project_id),
        file_asset_id=str(file_asset_id),
        operation_id=str(operation_id),
    )
    _check_read(role)
    return role


async def require_workspace_manager(
    workspace_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
) -> WorkspaceRole:
    role = await session.scalar(
        select(WorkspaceMembership.role).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
    )
    if role is None:
        raise _not_found()
    set_log_context(workspace_id=str(workspace_id))
    if role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
        raise _forbidden()
    return role


async def require_platform_operator(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if not user.is_platform_operator:
        raise _forbidden()
    return user
```

### `backend/app/api/file_activity.py` — complete new router file

```python
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_auth_db_session
from backend.app.core.authorization import require_file_asset_reader
from backend.app.models.enums import WorkspaceRole
from backend.app.schemas.file_activity import FileActivityPageResponse
from backend.app.services.file_activity import InvalidFileActivityCursor, list_file_activity

router = APIRouter(tags=["File Activity"])


@router.get(
    "/{file_asset_id}/activity",
    response_model=FileActivityPageResponse,
    status_code=status.HTTP_200_OK,
)
async def get_file_activity(
    file_asset_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_file_asset_reader)],
    session: Annotated[AsyncSession, Depends(get_auth_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> FileActivityPageResponse:
    try:
        page = await list_file_activity(session, file_asset_id, limit=limit, cursor=cursor)
    except InvalidFileActivityCursor as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file activity cursor is invalid.",
        ) from error

    return FileActivityPageResponse(
        items=page.items,
        limit=limit,
        next_cursor=page.next_cursor,
    )
```

### `backend/app/schemas/file_activity.py` — complete new schema file

```python
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from backend.app.models.enums import ProcessingOperationType


class FileActivityItem(BaseModel):
    source_type: Literal[
        "registration",
        "processing_operation",
        "xlsx_csv_transformation",
    ]
    source_id: UUID
    file_asset_id: UUID
    status: str
    created_at: datetime
    updated_at: datetime
    attempt_count: int
    last_error_code: str | None
    operation_type: ProcessingOperationType | None
    ingestion_batch_id: UUID | None
    processing_operation_id: UUID | None
    processing_created_at: datetime | None
    processing_updated_at: datetime | None
    worksheet_id: UUID | None
    output_file_asset_id: UUID | None


class FileActivityPageResponse(BaseModel):
    items: list[FileActivityItem]
    limit: int
    next_cursor: str | None
```

### `backend/app/services/file_activity.py` — complete new query and pagination service

```python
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
```

## Query and pagination behavior

- `require_file_asset_reader` performs the user/membership check before the endpoint calls `list_file_activity`; missing and non-member file IDs share the safe `404` path.
- The service query has one `UNION ALL` with three branches: linked registration operation, processing operations excluding XLSX-to-CSV, and transformations joined to their processing operation. Each branch and the outer query constrain the requested file ID.
- Transformations are represented once. The item’s source identity and `created_at`/`updated_at` are the transformation row; its lifecycle `status`, attempts, error code, and operation type are sourced from the linked processing operation. Processing ID and processing timestamps are separately included.
- The descending order is immutable source `created_at`, then source type, then source UUID. The cursor stores these same values. Cursor continuation uses the matching strict lexicographic “less than” predicate and fetches `limit + 1` rows to determine whether another page exists.
- Registration and processing items preserve their own source timestamps/status. Only safe error codes are selected; raw error text and storage/staging identifiers are not selected.