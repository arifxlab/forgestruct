from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_reader, require_project_writer
from backend.app.db.session import get_db_session
from backend.app.models.reconstruction import (
    AnalysisReport,
    ReconstructionJob,
    ReconstructionPlan,
    ReconstructionProject,
)
from backend.app.models.user import User
from backend.app.schemas.reconstruction import (
    AnalysisReportResponse,
    ReconstructionAnalysisArtifactsResponse,
    ReconstructionJobCreate,
    ReconstructionJobResponse,
    ReconstructionPlanResponse,
    ReconstructionProjectCreate,
    ReconstructionProjectResponse,
)
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_workflow import (
    ReconstructionAnalysisArtifactError,
    ReconstructionProjectNotAvailableError,
    ReconstructionProjectNotFoundError,
    ReconstructionSourceAssetNotFoundError,
    ReconstructionSourceAssetUnavailableError,
    ReconstructionSourceSpec,
    admit_reconstruction_job,
    create_reconstruction_project,
    get_analysis_report_revision,
)

router = APIRouter(tags=["Software Reconstruction"])


@router.post(
    "/projects/{project_id}/reconstruction-projects",
    response_model=ReconstructionProjectResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_writer)],
)
async def create_reconstruction_project_endpoint(
    project_id: UUID,
    payload: ReconstructionProjectCreate,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReconstructionProjectResponse:
    try:
        result = await create_reconstruction_project(
            session,
            project_id=project_id,
            created_by_user_id=user.id,
            display_name=payload.display_name,
        )
    except ReconstructionProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ReconstructionProjectNotAvailableError:
        raise HTTPException(
            status_code=409, detail="Archived projects cannot start reconstruction runs."
        ) from None
    return ReconstructionProjectResponse.model_validate(result)


@router.get(
    "/projects/{project_id}/reconstruction-projects",
    response_model=list[ReconstructionProjectResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_reconstruction_projects_endpoint(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ReconstructionProjectResponse]:
    projects = (
        await session.scalars(
            select(ReconstructionProject)
            .where(ReconstructionProject.project_id == project_id)
            .order_by(ReconstructionProject.created_at.desc(), ReconstructionProject.id)
        )
    ).all()
    return [ReconstructionProjectResponse.model_validate(project) for project in projects]


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}",
    response_model=ReconstructionProjectResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_reconstruction_project_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconstructionProjectResponse:
    project = await session.scalar(
        select(ReconstructionProject).where(
            ReconstructionProject.id == reconstruction_project_id,
            ReconstructionProject.project_id == project_id,
        )
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Reconstruction session not found.")
    return ReconstructionProjectResponse.model_validate(project)


@router.post(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs",
    response_model=ReconstructionJobResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_writer)],
)
async def create_reconstruction_job_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    payload: ReconstructionJobCreate,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconstructionJobResponse:
    try:
        job = await admit_reconstruction_job(
            session,
            project_id=project_id,
            reconstruction_project_id=reconstruction_project_id,
            strategy=payload.strategy,
            reconstruction_mode=payload.reconstruction_mode,
            sources=[
                ReconstructionSourceSpec(
                    file_asset_id=source.file_asset_id,
                    source_path=source.source_path,
                    role=source.role,
                )
                for source in payload.sources
            ],
        )
    except ReconstructionProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Reconstruction session not found.") from None
    except ReconstructionProjectNotAvailableError:
        raise HTTPException(
            status_code=409, detail="Archived projects cannot start reconstruction runs."
        ) from None
    except ReconstructionSourceAssetNotFoundError:
        raise HTTPException(
            status_code=404, detail="A source asset was not found in this project."
        ) from None
    except ReconstructionSourceAssetUnavailableError:
        raise HTTPException(
            status_code=409, detail="A source asset is not available for reconstruction."
        ) from None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None

    persisted_job = await session.scalar(
        select(ReconstructionJob)
        .options(
            selectinload(ReconstructionJob.sources), selectinload(ReconstructionJob.checkpoints)
        )
        .where(ReconstructionJob.id == job.id)
    )
    if persisted_job is None:
        raise HTTPException(status_code=500, detail="The reconstruction job could not be reloaded.")
    return ReconstructionJobResponse.model_validate(persisted_job)


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs",
    response_model=list[ReconstructionJobResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_reconstruction_jobs_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ReconstructionJobResponse]:
    exists = await session.scalar(
        select(ReconstructionProject.id).where(
            ReconstructionProject.id == reconstruction_project_id,
            ReconstructionProject.project_id == project_id,
        )
    )
    if exists is None:
        raise HTTPException(status_code=404, detail="Reconstruction session not found.")
    jobs = (
        await session.scalars(
            select(ReconstructionJob)
            .options(
                selectinload(ReconstructionJob.sources), selectinload(ReconstructionJob.checkpoints)
            )
            .where(ReconstructionJob.reconstruction_project_id == reconstruction_project_id)
            .order_by(ReconstructionJob.created_at.desc(), ReconstructionJob.id)
        )
    ).all()
    return [ReconstructionJobResponse.model_validate(job) for job in jobs]


def _job_query(project_id: UUID, session_id: UUID, job_id: UUID) -> Select[ReconstructionJob]:
    return (
        select(ReconstructionJob)
        .join(
            ReconstructionProject,
            ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
        )
        .where(
            ReconstructionProject.project_id == project_id,
            ReconstructionProject.id == session_id,
            ReconstructionJob.id == job_id,
        )
    )


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}",
    response_model=ReconstructionJobResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_reconstruction_job_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconstructionJobResponse:
    job = await session.scalar(
        _job_query(project_id, reconstruction_project_id, job_id).options(
            selectinload(ReconstructionJob.sources), selectinload(ReconstructionJob.checkpoints)
        )
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Reconstruction job not found.")
    return ReconstructionJobResponse.model_validate(job)


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/analysis",
    response_model=ReconstructionAnalysisArtifactsResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_reconstruction_analysis_artifacts_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconstructionAnalysisArtifactsResponse:
    job = await session.scalar(_job_query(project_id, reconstruction_project_id, job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Reconstruction job not found.")
    latest_report = await session.scalar(
        select(AnalysisReport)
        .where(AnalysisReport.reconstruction_job_id == job_id)
        .order_by(AnalysisReport.revision.desc())
        .limit(1)
    )
    report = None
    if latest_report is not None:
        try:
            report = await get_analysis_report_revision(
                session,
                job_id=job_id,
                report_id=latest_report.id,
                content_sha256=latest_report.content_sha256,
            )
        except ReconstructionAnalysisArtifactError as error:
            raise HTTPException(
                status_code=500, detail="Analysis report integrity validation failed."
            ) from error
    plan = await session.scalar(
        select(ReconstructionPlan)
        .where(ReconstructionPlan.reconstruction_job_id == job_id)
        .order_by(ReconstructionPlan.revision.desc())
        .limit(1)
    )
    plan_report = None
    if plan is not None:
        try:
            plan_report = await get_analysis_report_revision(
                session,
                job_id=job_id,
                report_id=plan.analysis_report_id,
                content_sha256=plan.analysis_report_sha256,
            )
            plan_hash = canonical_artifact_sha256(
                plan.payload,
                payload_schema_version=plan.payload_schema_version,
                canonicalization_version=plan.canonicalization_version,
            )
        except (ReconstructionAnalysisArtifactError, ValueError) as error:
            raise HTTPException(
                status_code=500, detail="Reconstruction plan integrity validation failed."
            ) from error
        if (
            plan.analysis_report_revision != plan_report.revision
            or plan.source_manifest_sha256 != job.manifest_sha256
            or plan_report.source_manifest_sha256 != job.manifest_sha256
            or plan.strategy != job.strategy
            or plan_hash != plan.content_sha256
        ):
            raise HTTPException(
                status_code=500, detail="Reconstruction plan integrity validation failed."
            )
    return ReconstructionAnalysisArtifactsResponse(
        report=AnalysisReportResponse.model_validate(report) if report is not None else None,
        plan=ReconstructionPlanResponse.model_validate(plan) if plan is not None else None,
        plan_report=(
            AnalysisReportResponse.model_validate(plan_report) if plan_report is not None else None
        ),
    )
