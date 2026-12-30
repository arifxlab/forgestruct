from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.contracts import AIAnalysisKind
from backend.app.ai.providers.registry import provider_diagnostics
from backend.app.core.auth import get_current_user
from backend.app.core.authorization import (
    require_platform_operator,
    require_project_reader,
    require_project_writer,
)
from backend.app.core.config import Settings, get_settings
from backend.app.db.session import get_db_session
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.enums import WorkspaceRole
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.user import User
from backend.app.schemas.ai_analysis import (
    AIAnalysisAdmissionRequest,
    AIAnalysisPage,
    AIAnalysisResponse,
)
from backend.app.services.ai_analysis import (
    AIAnalysisFilesUnavailableError,
    AIAnalysisIdempotencyConflictError,
    AIAnalysisProjectNotFoundError,
    AIAnalysisUnavailableError,
    AIAnalysisUsageLimitError,
    admit_ai_analysis,
)

router = APIRouter(tags=["AI Analysis"])


def _response(analysis: AIAnalysis, operation: ProcessingOperation) -> AIAnalysisResponse:
    return AIAnalysisResponse(
        id=analysis.id,
        project_id=analysis.project_id,
        operation_id=operation.id,
        analysis_type=AIAnalysisKind(analysis.analysis_type),
        status=operation.status,
        attempt_count=operation.attempt_count,
        last_error_code=operation.last_error_code,
        last_error=operation.last_error,
        sources=analysis.sources,
        provider=analysis.provider,
        model=analysis.model,
        result=analysis.result,
        usage=analysis.usage,
        created_at=analysis.created_at,
        completed_at=analysis.completed_at,
    )


@router.get("/capabilities")
async def ai_capabilities(
    _user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    diagnostics = provider_diagnostics(settings)
    return {
        "enabled": settings.ai_provider != "none",
        "available": diagnostics["available"],
        "max_files_per_analysis": settings.ai_max_files_per_analysis,
        "status": (
            "disabled"
            if settings.ai_provider == "none"
            else "available"
            if diagnostics["available"]
            else "unavailable"
        ),
        "capabilities": [kind.value for kind in AIAnalysisKind],
    }


@router.get("/platform/diagnostics")
async def ai_provider_diagnostics(
    _operator: Annotated[User, Depends(require_platform_operator)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    return provider_diagnostics(settings)


@router.post(
    "/projects/{project_id}/ai-analyses",
    response_model=AIAnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def submit_ai_analysis(
    project_id: UUID,
    request: AIAnalysisAdmissionRequest,
    _writer_role: Annotated[WorkspaceRole, Depends(require_project_writer)],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", min_length=1, max_length=128),
    ] = None,
) -> AIAnalysisResponse:
    try:
        admitted = await admit_ai_analysis(
            session,
            project_id=project_id,
            analysis_type=request.analysis_type,
            source_file_ids=request.source_file_ids,
            idempotency_key=idempotency_key or uuid4().hex,
            settings=settings,
            actor_user_id=user.id,
        )
    except AIAnalysisUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI analysis is disabled or its provider is not configured.",
        ) from None
    except AIAnalysisProjectNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        ) from None
    except AIAnalysisFilesUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more selected files are unavailable in this project.",
        ) from None
    except AIAnalysisIdempotencyConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The idempotency key was already used for a different AI request.",
        ) from None
    except AIAnalysisUsageLimitError:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="This project has reached its configured daily AI analysis limit.",
        ) from None
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from None
    return _response(admitted.analysis, admitted.operation)


@router.get("/projects/{project_id}/ai-analyses", response_model=AIAnalysisPage)
async def list_project_ai_analyses(
    project_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_project_reader)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> AIAnalysisPage:
    rows = (
        await session.execute(
            select(AIAnalysis, ProcessingOperation)
            .join(
                ProcessingOperation,
                ProcessingOperation.id == AIAnalysis.processing_operation_id,
            )
            .where(AIAnalysis.project_id == project_id)
            .order_by(AIAnalysis.created_at.desc(), AIAnalysis.id.desc())
            .limit(limit)
        )
    ).all()
    return AIAnalysisPage(
        items=[_response(analysis, operation) for analysis, operation in rows],
        limit=limit,
    )


@router.get(
    "/projects/{project_id}/ai-analyses/{analysis_id}",
    response_model=AIAnalysisResponse,
)
async def get_project_ai_analysis(
    project_id: UUID,
    analysis_id: UUID,
    _reader_role: Annotated[WorkspaceRole, Depends(require_project_reader)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AIAnalysisResponse:
    row = (
        await session.execute(
            select(AIAnalysis, ProcessingOperation)
            .join(
                ProcessingOperation,
                ProcessingOperation.id == AIAnalysis.processing_operation_id,
            )
            .where(AIAnalysis.project_id == project_id, AIAnalysis.id == analysis_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI analysis not found.")
    return _response(row[0], row[1])
