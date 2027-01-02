from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.auth import get_current_user
from backend.app.core.authorization import require_project_reader, require_project_writer
from backend.app.core.config import Settings, get_settings
from backend.app.core.temporary_download import TemporaryFileResponse
from backend.app.db.session import AsyncSessionFactory, get_db_session
from backend.app.models.reconstruction import (
    AnalysisReport,
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    OutputPackage,
    ReconstructionJob,
    ReconstructionPlan,
    ReconstructionProject,
    ReconstructionRepairAttempt,
)
from backend.app.models.user import User
from backend.app.schemas.reconstruction import (
    AnalysisReportResponse,
    GeneratedProjectRevisionResponse,
    GeneratedProjectValidationResultResponse,
    OutputPackageResponse,
    ReconstructionAnalysisArtifactsResponse,
    ReconstructionJobCreate,
    ReconstructionJobResponse,
    ReconstructionPlanResponse,
    ReconstructionProjectCreate,
    ReconstructionProjectResponse,
    ReconstructionRepairAttemptResponse,
)
from backend.app.services.reconstruction_artifact_hashing import canonical_artifact_sha256
from backend.app.services.reconstruction_generation_service import copy_generated_project_archive
from backend.app.services.reconstruction_packaging_service import copy_output_package_archive
from backend.app.services.reconstruction_workflow import (
    ReconstructionAnalysisArtifactError,
    ReconstructionJobTransitionError,
    ReconstructionProjectNotAvailableError,
    ReconstructionProjectNotFoundError,
    ReconstructionSourceAssetNotFoundError,
    ReconstructionSourceAssetUnavailableError,
    ReconstructionSourceSpec,
    admit_reconstruction_job,
    cancel_reconstruction_job,
    create_reconstruction_project,
    get_analysis_report_revision,
    retry_reconstruction_job,
)

router = APIRouter(tags=["Software Reconstruction"])


@contextmanager
def _admission_errors() -> Iterator[None]:
    """Turn the reasons why a job cannot be queued into API responses."""

    try:
        yield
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


async def _require_job(
    session: AsyncSession, project_id: UUID, session_id: UUID, job_id: UUID
) -> None:
    """Check the scope of the job, and leave no transaction open for the service that follows."""

    found = await session.scalar(
        _job_query(project_id, session_id, job_id).with_only_columns(ReconstructionJob.id)
    )
    await session.rollback()
    if found is None:
        raise HTTPException(status_code=404, detail="Reconstruction job not found.")


async def _job_response(session: AsyncSession, job_id: UUID) -> ReconstructionJobResponse:
    job = await session.scalar(
        select(ReconstructionJob)
        .options(
            selectinload(ReconstructionJob.sources), selectinload(ReconstructionJob.checkpoints)
        )
        .where(ReconstructionJob.id == job_id)
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise HTTPException(status_code=500, detail="The reconstruction job could not be reloaded.")
    return ReconstructionJobResponse.model_validate(job)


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
    user: Annotated[User, Depends(get_current_user)],
) -> ReconstructionJobResponse:
    with _admission_errors():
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
            ai_repair_allowed_by=user.id if payload.ai_repair_enabled else None,
        )
    return await _job_response(session, job.id)


@router.post(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/cancel",
    response_model=ReconstructionJobResponse,
    dependencies=[Depends(require_project_writer)],
)
async def cancel_reconstruction_job_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconstructionJobResponse:
    await _require_job(session, project_id, reconstruction_project_id, job_id)
    try:
        await cancel_reconstruction_job(session, job_id)
    except ReconstructionJobTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return await _job_response(session, job_id)


@router.post(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/retry",
    response_model=ReconstructionJobResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_project_writer)],
)
async def retry_reconstruction_job_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user: Annotated[User, Depends(get_current_user)],
) -> ReconstructionJobResponse:
    await _require_job(session, project_id, reconstruction_project_id, job_id)
    try:
        with _admission_errors():
            job = await retry_reconstruction_job(session, job_id, requested_by=user.id)
    except ReconstructionJobTransitionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return await _job_response(session, job.id)


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/validation-results",
    response_model=list[GeneratedProjectValidationResultResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_validation_results_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[GeneratedProjectValidationResultResponse]:
    await _require_job(session, project_id, reconstruction_project_id, job_id)
    rows = await session.scalars(
        select(GeneratedProjectValidationResult)
        .where(GeneratedProjectValidationResult.reconstruction_job_id == job_id)
        .order_by(GeneratedProjectValidationResult.created_at, GeneratedProjectValidationResult.id)
    )
    return [GeneratedProjectValidationResultResponse.model_validate(row) for row in rows]


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/repair-attempts",
    response_model=list[ReconstructionRepairAttemptResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_repair_attempts_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ReconstructionRepairAttemptResponse]:
    await _require_job(session, project_id, reconstruction_project_id, job_id)
    rows = await session.scalars(
        select(ReconstructionRepairAttempt)
        .where(ReconstructionRepairAttempt.reconstruction_job_id == job_id)
        .order_by(ReconstructionRepairAttempt.attempt_number)
    )
    return [ReconstructionRepairAttemptResponse.model_validate(row) for row in rows]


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


def _generated_revision_query(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
) -> Select[GeneratedProjectRevision]:
    return (
        select(GeneratedProjectRevision)
        .join(
            ReconstructionJob,
            ReconstructionJob.id == GeneratedProjectRevision.reconstruction_job_id,
        )
        .join(
            ReconstructionProject,
            ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
        )
        .where(
            ReconstructionProject.project_id == project_id,
            ReconstructionProject.id == reconstruction_project_id,
            ReconstructionJob.id == job_id,
            GeneratedProjectRevision.parent_project_id == project_id,
        )
    )


def _output_package_query(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
) -> Select[OutputPackage]:
    return (
        select(OutputPackage)
        .join(ReconstructionJob, ReconstructionJob.id == OutputPackage.reconstruction_job_id)
        .join(
            ReconstructionProject,
            ReconstructionProject.id == ReconstructionJob.reconstruction_project_id,
        )
        .where(
            ReconstructionProject.project_id == project_id,
            ReconstructionProject.id == reconstruction_project_id,
            ReconstructionJob.id == job_id,
            OutputPackage.parent_project_id == project_id,
        )
    )


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions",
    response_model=list[GeneratedProjectRevisionResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_generated_project_revisions_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[GeneratedProjectRevisionResponse]:
    revisions = (
        await session.scalars(
            _generated_revision_query(project_id, reconstruction_project_id, job_id).order_by(
                GeneratedProjectRevision.revision_number
            )
        )
    ).all()
    return [GeneratedProjectRevisionResponse.model_validate(item) for item in revisions]


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}",
    response_model=GeneratedProjectRevisionResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_generated_project_revision_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    revision_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> GeneratedProjectRevisionResponse:
    revision = await session.scalar(
        _generated_revision_query(project_id, reconstruction_project_id, job_id).where(
            GeneratedProjectRevision.id == revision_id
        )
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Generated project revision not found.")
    return GeneratedProjectRevisionResponse.model_validate(revision)


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}/archive",
    response_class=FileResponse,
    dependencies=[Depends(require_project_reader)],
)
async def download_generated_project_revision_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    revision_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    revision_exists = await session.scalar(
        _generated_revision_query(project_id, reconstruction_project_id, job_id)
        .where(GeneratedProjectRevision.id == revision_id)
        .with_only_columns(GeneratedProjectRevision.id)
    )
    if revision_exists is None:
        raise HTTPException(status_code=404, detail="Generated project revision not found.")
    # The session stays open until the archive is sent, which can take a slow client minutes.
    await session.close()
    directory = TemporaryDirectory(prefix="forgestruct-revision-download-")
    try:
        revision, archive_path = await copy_generated_project_archive(
            AsyncSessionFactory, revision_id, Path(directory.name), settings=settings
        )
    except BaseException:
        directory.cleanup()
        raise
    return TemporaryFileResponse(
        archive_path,
        directory=directory,
        media_type="application/zip",
        filename=f"generated-project-revision-{revision.revision_number}.zip",
    )


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages",
    response_model=list[OutputPackageResponse],
    dependencies=[Depends(require_project_reader)],
)
async def list_output_packages_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[OutputPackageResponse]:
    packages = (
        await session.scalars(
            _output_package_query(project_id, reconstruction_project_id, job_id).order_by(
                OutputPackage.created_at,
                OutputPackage.id,
            )
        )
    ).all()
    return [OutputPackageResponse.model_validate(package) for package in packages]


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}",
    response_model=OutputPackageResponse,
    dependencies=[Depends(require_project_reader)],
)
async def get_output_package_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    package_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OutputPackageResponse:
    package = await session.scalar(
        _output_package_query(project_id, reconstruction_project_id, job_id).where(
            OutputPackage.id == package_id
        )
    )
    if package is None:
        raise HTTPException(status_code=404, detail="Output package not found.")
    return OutputPackageResponse.model_validate(package)


@router.get(
    "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}/archive",
    response_class=FileResponse,
    dependencies=[Depends(require_project_reader)],
)
async def download_output_package_endpoint(
    project_id: UUID,
    reconstruction_project_id: UUID,
    job_id: UUID,
    package_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    package_exists = await session.scalar(
        _output_package_query(project_id, reconstruction_project_id, job_id)
        .where(OutputPackage.id == package_id)
        .with_only_columns(OutputPackage.id)
    )
    if package_exists is None:
        raise HTTPException(status_code=404, detail="Output package not found.")
    await session.close()
    directory = TemporaryDirectory(prefix="forgestruct-package-download-")
    try:
        package, archive_path = await copy_output_package_archive(
            AsyncSessionFactory, package_id, Path(directory.name), settings=settings
        )
    except BaseException:
        directory.cleanup()
        raise
    return TemporaryFileResponse(
        archive_path,
        directory=directory,
        media_type="application/zip",
        filename=f"reconstruction-output-{package.id}.zip",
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
