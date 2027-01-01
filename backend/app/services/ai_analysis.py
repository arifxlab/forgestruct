import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai.analysis import AIAnalysisExecutionResult
from backend.app.ai.contracts import AIAnalysisKind
from backend.app.ai.providers.registry import provider_diagnostics
from backend.app.core.config import Settings
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.enums import (
    FileAssetStatus,
    ProcessingOperationStatus,
    ProcessingOperationType,
    ProjectStatus,
    SecurityAuditAction,
)
from backend.app.models.file_asset import FileAsset
from backend.app.models.processing_operation import ProcessingOperation
from backend.app.models.project import Project
from backend.app.services.processing_claim import ProcessingClaim
from backend.app.services.security_audit import record_user_action


class AIAnalysisAdmissionError(ValueError):
    """Base class for safe AI analysis admission failures."""


class AIAnalysisUnavailableError(AIAnalysisAdmissionError):
    """The configured AI provider is disabled or not configured."""


class AIAnalysisProjectNotFoundError(AIAnalysisAdmissionError):
    """The project does not exist or is archived."""


class AIAnalysisFilesUnavailableError(AIAnalysisAdmissionError):
    """One or more selected files do not belong to this project or are unavailable."""


class AIAnalysisIdempotencyConflictError(AIAnalysisAdmissionError):
    """An idempotency key was reused for a different request."""


class AIAnalysisUsageLimitError(AIAnalysisAdmissionError):
    """The project has reached its configured rolling daily AI request limit."""


class AIAnalysisLeaseLostError(RuntimeError):
    """The worker no longer owns the fenced AI operation lease."""


class AIAnalysisAlreadyCompletedError(RuntimeError):
    """A durable analysis result already exists for the operation."""


@dataclass(frozen=True, slots=True)
class AdmittedAIAnalysis:
    analysis: AIAnalysis
    operation: ProcessingOperation


async def admit_ai_analysis(
    session: AsyncSession,
    *,
    project_id: UUID,
    analysis_type: AIAnalysisKind,
    source_file_ids: list[UUID],
    idempotency_key: str,
    settings: Settings,
    actor_user_id: UUID,
) -> AdmittedAIAnalysis:
    """Create one project-scoped AI operation using the existing durable operation table."""

    if session.in_transaction():
        raise RuntimeError(
            "AI analysis admission requires a session without an active transaction."
        )
    if not provider_diagnostics(settings)["available"]:
        raise AIAnalysisUnavailableError
    normalized_key = idempotency_key.strip()
    if not normalized_key or len(normalized_key) > 128:
        raise ValueError("The idempotency key must contain between 1 and 128 characters.")
    unique_file_ids = sorted(set(source_file_ids), key=str)
    if not unique_file_ids or len(unique_file_ids) > settings.ai_max_files_per_analysis:
        raise ValueError("The analysis must select a bounded, non-empty set of project files.")
    if analysis_type == AIAnalysisKind.FILE_INTELLIGENCE and len(unique_file_ids) != 1:
        raise ValueError("File intelligence requires exactly one source file.")

    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "analysis_type": analysis_type.value,
                "source_file_ids": [str(item) for item in unique_file_ids],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    async with session.begin():
        project = await session.scalar(
            select(Project).where(Project.id == project_id).with_for_update()
        )
        if project is None or project.status != ProjectStatus.ACTIVE:
            raise AIAnalysisProjectNotFoundError

        existing = await session.scalar(
            select(AIAnalysis).where(
                AIAnalysis.project_id == project_id,
                AIAnalysis.idempotency_key == normalized_key,
            )
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise AIAnalysisIdempotencyConflictError
            operation = await session.get(ProcessingOperation, existing.processing_operation_id)
            if operation is None:
                raise RuntimeError("The persisted AI analysis has no processing operation.")
            return AdmittedAIAnalysis(existing, operation)

        daily_count = await session.scalar(
            select(func.count(AIAnalysis.id)).where(
                AIAnalysis.project_id == project_id,
                AIAnalysis.created_at >= func.clock_timestamp() - text("interval '1 day'"),
            )
        )
        if int(daily_count or 0) >= settings.ai_max_daily_requests_per_project:
            raise AIAnalysisUsageLimitError

        assets = (
            (
                await session.execute(
                    select(FileAsset)
                    .where(
                        FileAsset.project_id == project_id,
                        FileAsset.id.in_(unique_file_ids),
                        FileAsset.status == FileAssetStatus.AVAILABLE,
                    )
                    .order_by(FileAsset.id)
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        assets_by_id = {asset.id: asset for asset in assets}
        if len(assets_by_id) != len(unique_file_ids) or any(
            assets_by_id[file_id].sha256 is None for file_id in unique_file_ids
        ):
            raise AIAnalysisFilesUnavailableError

        source_records = [
            {
                "file_id": str(file_id),
                "filename": assets_by_id[file_id].original_filename or "[filename unavailable]",
                "sha256": assets_by_id[file_id].sha256,
                "ordinal": ordinal,
            }
            for ordinal, file_id in enumerate(unique_file_ids)
        ]
        operation = ProcessingOperation(
            file_asset_id=unique_file_ids[0],
            operation_type=ProcessingOperationType.AI_ANALYSIS,
            operation_key=f"ai:{normalized_key}",
            status=ProcessingOperationStatus.PENDING,
        )
        session.add(operation)
        await session.flush()
        analysis = AIAnalysis(
            project_id=project_id,
            processing_operation_id=operation.id,
            analysis_type=analysis_type.value,
            idempotency_key=normalized_key,
            request_fingerprint=fingerprint,
            sources=source_records,
        )
        session.add(analysis)
        # This request lets the content of the files leave the platform.
        record_user_action(
            session,
            SecurityAuditAction.AI_ANALYSIS_REQUESTED,
            actor_user_id=actor_user_id,
            project_id=project_id,
            file_asset_id=unique_file_ids[0] if len(unique_file_ids) == 1 else None,
        )
        await session.flush()
        return AdmittedAIAnalysis(analysis, operation)


async def complete_ai_analysis(
    session: AsyncSession,
    claim: ProcessingClaim,
    result: AIAnalysisExecutionResult,
) -> None:
    """Persist a validated AI result and complete its operation under current fencing."""

    if session.in_transaction():
        raise RuntimeError("AI analysis completion requires ownership of the session transaction.")
    if claim.operation_type != ProcessingOperationType.AI_ANALYSIS.value:
        raise ValueError("AI analysis completion received a different operation type.")

    async with session.begin():
        operation_id = (
            await session.execute(
                update(ProcessingOperation)
                .where(
                    ProcessingOperation.id == claim.operation_id,
                    ProcessingOperation.file_asset_id == claim.file_asset_id,
                    ProcessingOperation.operation_type == ProcessingOperationType.AI_ANALYSIS,
                    ProcessingOperation.status == ProcessingOperationStatus.PROCESSING,
                    ProcessingOperation.lease_generation == claim.lease_generation,
                    ProcessingOperation.lease_owner == claim.lease_owner,
                    ProcessingOperation.lease_expires_at > func.clock_timestamp(),
                )
                .values(
                    status=ProcessingOperationStatus.COMPLETED,
                    lease_owner=None,
                    lease_expires_at=None,
                    next_attempt_at=None,
                    last_error_code=None,
                    last_error=None,
                    last_attempt_finished_at=func.clock_timestamp(),
                )
                .returning(ProcessingOperation.id)
            )
        ).scalar_one_or_none()
        if operation_id is None:
            raise AIAnalysisLeaseLostError

        analysis = await session.scalar(
            select(AIAnalysis)
            .where(
                AIAnalysis.id == result.analysis_id,
                AIAnalysis.processing_operation_id == operation_id,
            )
            .with_for_update()
        )
        if analysis is None or analysis.result is not None:
            raise AIAnalysisAlreadyCompletedError
        completed_at = await session.scalar(select(func.clock_timestamp()))
        if completed_at is None:
            raise RuntimeError("Database clock returned no timestamp during AI completion.")
        analysis.context_sha256 = result.context_sha256
        analysis.provider = result.provider
        analysis.model = result.model
        analysis.result = result.result.model_dump(mode="json")
        analysis.usage = result.usage.model_dump(mode="json", exclude_none=True)
        analysis.completed_at = completed_at
        analysis.updated_at = completed_at
