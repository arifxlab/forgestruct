from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_reader, require_project_writer
from backend.app.db.session import get_db_session
from backend.app.models.reconstruction import ModernizationPlan, ModernizationRun
from backend.app.models.user import User
from backend.app.schemas.modernization import (
    ModernizationPlanResponse,
    ModernizationRunCreate,
    ModernizationRunResponse,
)
from backend.app.services.modernization_workflow import (
    ModernizationAcknowledgementError,
    ModernizationBaselineNotEligibleError,
    ModernizationBaselineNotFoundError,
    ModernizationProjectNotFoundError,
    ModernizationRunNotCancelableError,
    admit_modernization_run,
    cancel_modernization_run,
)

router = APIRouter(tags=["Software Modernization"])


@router.post(
    "/projects/{project_id}/modernization-runs",
    response_model=ModernizationRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_project_writer)],
)
async def create_modernization_run_endpoint(
    project_id: UUID,
    payload: ModernizationRunCreate,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[User, Depends(get_current_user)],
) -> ModernizationRunResponse:
    try:
        run = await admit_modernization_run(
            session,
            parent_project_id=project_id,
            reconstruction_job_id=payload.reconstruction_job_id,
            input_revision_id=payload.input_revision_id,
            created_by_user_id=user.id,
            acknowledge_partial_baseline=payload.acknowledge_partial_baseline,
            acknowledged_limitation_codes=payload.acknowledged_limitation_codes,
        )
    except ModernizationProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ModernizationBaselineNotFoundError:
        raise HTTPException(status_code=404, detail="Reconstruction baseline not found.") from None
    except ModernizationAcknowledgementError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except ModernizationBaselineNotEligibleError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return ModernizationRunResponse.model_validate(run)


@router.get(
    "/projects/{project_id}/modernization-runs",
    response_model=list[ModernizationRunResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_modernization_runs_endpoint(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ModernizationRunResponse]:
    runs = (
        await session.scalars(
            select(ModernizationRun)
            .where(ModernizationRun.parent_project_id == project_id)
            .order_by(ModernizationRun.created_at.desc(), ModernizationRun.id)
        )
    ).all()
    return [ModernizationRunResponse.model_validate(run) for run in runs]


@router.get(
    "/projects/{project_id}/modernization-runs/{run_id}",
    response_model=ModernizationRunResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_modernization_run_endpoint(
    project_id: UUID,
    run_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ModernizationRunResponse:
    run = await session.scalar(
        select(ModernizationRun).where(
            ModernizationRun.id == run_id,
            ModernizationRun.parent_project_id == project_id,
        )
    )
    if run is None:
        raise HTTPException(status_code=404, detail="Modernization run not found.")
    return ModernizationRunResponse.model_validate(run)


@router.post(
    "/projects/{project_id}/modernization-runs/{run_id}/cancel",
    response_model=ModernizationRunResponse,
    dependencies=[Depends(require_project_writer)],
)
async def cancel_modernization_run_endpoint(
    project_id: UUID,
    run_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ModernizationRunResponse:
    try:
        run = await cancel_modernization_run(
            session,
            parent_project_id=project_id,
            run_id=run_id,
        )
    except ModernizationProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ModernizationBaselineNotFoundError:
        raise HTTPException(status_code=404, detail="Modernization run not found.") from None
    except ModernizationRunNotCancelableError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return ModernizationRunResponse.model_validate(run)


@router.get(
    "/projects/{project_id}/modernization-runs/{run_id}/plan",
    response_model=ModernizationPlanResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_modernization_plan_endpoint(
    project_id: UUID,
    run_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ModernizationPlanResponse:
    run_exists = await session.scalar(
        select(ModernizationRun.id).where(
            ModernizationRun.id == run_id,
            ModernizationRun.parent_project_id == project_id,
        )
    )
    if run_exists is None:
        raise HTTPException(status_code=404, detail="Modernization run not found.")
    plan = await session.scalar(
        select(ModernizationPlan)
        .where(ModernizationPlan.modernization_run_id == run_id)
        .order_by(ModernizationPlan.revision.desc())
        .limit(1)
    )
    if plan is None:
        raise HTTPException(status_code=409, detail="The modernization plan is not available yet.")
    return ModernizationPlanResponse.model_validate(plan)
