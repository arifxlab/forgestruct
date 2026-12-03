import asyncio
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.models.enums import FileRegistrationStatus
from backend.app.services.file_registration_claim import claim_next_registration
from backend.app.services.file_registration_completion import (
    RegistrationCompletionIntegrityError,
    RegistrationCompletionLeaseLostError,
    complete_file_registration,
)
from backend.app.services.file_registration_failure import (
    RegistrationFailureDisposition,
    RegistrationFailureLeaseLostError,
    RegistrationFailureResult,
    transition_registration_failure,
)
from backend.app.services.file_registration_lease import (
    renew_registration_lease,
)
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.staging.exceptions import StagingObjectNotFoundError
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.storage.local import StorageObjectNotFoundError
from backend.app.storage.protocols import StorageBackend
from backend.app.storage.types import StoredObjectMetadata


class RegistrationWorkerOutcome(StrEnum):
    NO_WORK = "no_work"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"
    LEASE_LOST = "lease_lost"


@dataclass(frozen=True, slots=True)
class RegistrationWorkerResult:
    operation_id: UUID | None
    outcome: RegistrationWorkerOutcome


class _LeaseLostError(RuntimeError):
    pass


class _RegistrationProcessingError(RuntimeError):
    def __init__(
        self,
        disposition: RegistrationFailureDisposition,
        error_code: str,
        error_message: str,
    ) -> None:
        super().__init__(error_message)
        self.disposition = disposition
        self.error_code = error_code
        self.error_message = error_message


class FileRegistrationWorker:
    """Execute one durable file-registration operation at a time."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        staging: DurableStagingBackend,
        storage: StorageBackend,
        settings: Settings,
        worker_id: str,
    ) -> None:
        self._session_factory = session_factory
        self._staging = staging
        self._storage = storage
        self._settings = settings
        self._worker_id = worker_id

    async def run_once(self) -> RegistrationWorkerResult:
        """Claim and process at most one eligible registration operation."""

        async with self._session_factory() as session:
            claim = await claim_next_registration(
                session,
                worker_id=self._worker_id,
                lease_seconds=self._settings.registration_worker_lease_seconds,
                max_attempts=self._settings.registration_worker_max_attempts,
            )

        if claim is None:
            return RegistrationWorkerResult(
                operation_id=None,
                outcome=RegistrationWorkerOutcome.NO_WORK,
            )

        return await self.process_claim(claim)

    async def process_claim(self, claim: RegistrationClaim) -> RegistrationWorkerResult:
        """Process a previously claimed operation while renewing its lease."""

        lease_lost = asyncio.Event()
        renewal_task = asyncio.create_task(self._renew_lease_until_stopped(claim, lease_lost))

        try:
            try:
                verified = await self._verify_or_publish(claim, lease_lost)
                self._ensure_lease(lease_lost)

                async with self._session_factory() as session:
                    await complete_file_registration(session, claim, verified)

            except (_LeaseLostError, RegistrationCompletionLeaseLostError):
                return RegistrationWorkerResult(
                    operation_id=claim.operation_id,
                    outcome=RegistrationWorkerOutcome.LEASE_LOST,
                )
            except RegistrationCompletionIntegrityError:
                return await self._record_failure(
                    claim,
                    RegistrationFailureDisposition.INTEGRITY,
                    "completion_integrity_conflict",
                    "Registration completion failed an integrity check.",
                )
            except _RegistrationProcessingError as error:
                return await self._record_failure(
                    claim,
                    error.disposition,
                    error.error_code,
                    error.error_message,
                )
            except Exception:
                return await self._record_failure(
                    claim,
                    RegistrationFailureDisposition.RETRYABLE,
                    "registration_worker_error",
                    "File registration processing failed.",
                )

            return RegistrationWorkerResult(
                operation_id=claim.operation_id,
                outcome=RegistrationWorkerOutcome.COMPLETED,
            )
        finally:
            renewal_task.cancel()
            with suppress(asyncio.CancelledError):
                await renewal_task

    async def _renew_lease_until_stopped(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> None:
        """Keep the claim alive until processing exits or renewal becomes uncertain."""

        while not lease_lost.is_set():
            await asyncio.sleep(self._settings.registration_worker_lease_renewal_seconds)

            if lease_lost.is_set():
                return

            try:
                async with self._session_factory() as session:
                    await renew_registration_lease(
                        session,
                        claim,
                        lease_seconds=self._settings.registration_worker_lease_seconds,
                    )
            except Exception:
                lease_lost.set()
                return

    @staticmethod
    def _ensure_lease(lease_lost: asyncio.Event) -> None:
        if lease_lost.is_set():
            raise _LeaseLostError

    async def _verify_or_publish(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> StoredObjectMetadata:
        self._ensure_lease(lease_lost)
        existing = await self._inspect_existing_storage(claim, lease_lost)

        if existing is not None:
            return existing

        staged_path = await self._verify_staged_object(claim, lease_lost)
        self._ensure_lease(lease_lost)

        try:
            await self._storage.store(staged_path, claim.storage_key)
        except Exception:
            self._ensure_lease(lease_lost)
            recovered = await self._recover_publication(claim, lease_lost)
            if recovered is not None:
                return recovered

            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_publication_failed",
                "Permanent storage publication failed and no matching object was found.",
            ) from None

        self._ensure_lease(lease_lost)

        try:
            verified = await self._storage.inspect(claim.storage_key)
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_verification_failed",
                "Published storage content could not be verified.",
            ) from None

        self._ensure_lease(lease_lost)
        self._verify_storage_metadata(claim, verified)
        return verified

    async def _inspect_existing_storage(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> StoredObjectMetadata | None:
        try:
            exists = await self._storage.exists(claim.storage_key)
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_inspection_failed",
                "Permanent storage availability could not be determined.",
            ) from None

        self._ensure_lease(lease_lost)

        if not exists:
            return None

        try:
            verified = await self._storage.inspect(claim.storage_key)
        except StorageObjectNotFoundError:
            self._ensure_lease(lease_lost)
            return None
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_inspection_failed",
                "Existing permanent storage content could not be verified.",
            ) from None

        self._ensure_lease(lease_lost)
        self._verify_storage_metadata(claim, verified)
        return verified

    async def _verify_staged_object(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> Path:
        try:
            metadata = await self._staging.inspect(claim.staging_key)
        except StagingObjectNotFoundError:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "staging_object_missing",
                "The staged object required by this registration is missing.",
            ) from None
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "staging_inspection_failed",
                "Staged content could not be inspected.",
            ) from None

        self._ensure_lease(lease_lost)

        if (
            metadata.staging_key != claim.staging_key
            or metadata.size_bytes != claim.size_bytes
            or metadata.sha256 != claim.sha256
        ):
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "staging_integrity_conflict",
                "Staged content does not match the registration metadata.",
            )

        try:
            staged_path = await self._staging.get_ready_path(claim.staging_key)
        except StagingObjectNotFoundError:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "staging_object_missing",
                "The staged object required by this registration is missing.",
            ) from None
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "staging_access_failed",
                "Staged content could not be accessed.",
            ) from None

        self._ensure_lease(lease_lost)
        return staged_path

    async def _recover_publication(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> StoredObjectMetadata | None:
        try:
            recovered = await self._storage.inspect(claim.storage_key)
        except StorageObjectNotFoundError:
            self._ensure_lease(lease_lost)
            return None
        except Exception:
            self._ensure_lease(lease_lost)
            return None

        self._ensure_lease(lease_lost)
        self._verify_storage_metadata(claim, recovered)
        return recovered

    @staticmethod
    def _verify_storage_metadata(
        claim: RegistrationClaim,
        verified: StoredObjectMetadata,
    ) -> None:
        if (
            verified.storage_key != claim.storage_key
            or verified.size_bytes != claim.size_bytes
            or verified.sha256 != claim.sha256
        ):
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "storage_integrity_conflict",
                "Permanent storage content does not match the registration metadata.",
            )

    async def _record_failure(
        self,
        claim: RegistrationClaim,
        disposition: RegistrationFailureDisposition,
        error_code: str,
        error_message: str,
    ) -> RegistrationWorkerResult:
        """Persist a classified failure using the existing fenced transition."""
        try:
            async with self._session_factory() as session:
                result: RegistrationFailureResult = await transition_registration_failure(
                    session,
                    claim,
                    disposition=disposition,
                    error_code=error_code,
                    error_message=error_message,
                    max_attempts=self._settings.registration_worker_max_attempts,
                    initial_delay_seconds=(self._settings.registration_retry_initial_delay_seconds),
                    backoff_multiplier=self._settings.registration_retry_backoff_multiplier,
                    max_delay_seconds=self._settings.registration_retry_max_delay_seconds,
                    jitter_ratio=self._settings.registration_retry_jitter_ratio,
                )
        except RegistrationFailureLeaseLostError:
            return RegistrationWorkerResult(
                operation_id=claim.operation_id,
                outcome=RegistrationWorkerOutcome.LEASE_LOST,
            )

        outcome_by_status = {
            FileRegistrationStatus.RETRY_WAIT: RegistrationWorkerOutcome.RETRY_WAIT,
            FileRegistrationStatus.FAILED: RegistrationWorkerOutcome.FAILED,
            FileRegistrationStatus.NEEDS_ATTENTION: RegistrationWorkerOutcome.NEEDS_ATTENTION,
        }
        return RegistrationWorkerResult(
            operation_id=claim.operation_id,
            outcome=outcome_by_status[result.status],
        )
