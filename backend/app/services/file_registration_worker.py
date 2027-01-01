import asyncio
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.config import Settings
from backend.app.core.disk_capacity import is_disk_full_error
from backend.app.core.exception_reporting import describe_exception
from backend.app.core.logging import get_logger
from backend.app.models.enums import FileRegistrationStatus, MalwareScanStatus
from backend.app.scanning.protocols import (
    MalwareScanIncompleteError,
    MalwareScanner,
    MalwareScannerUnavailableError,
)
from backend.app.services.file_classification import classify_file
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
from backend.app.services.registration_inspection import (
    ContentInspection,
    RegistrationInspectionLeaseLostError,
    load_scan_verdict,
    record_registration_inspection,
)
from backend.app.services.registration_staging_recovery import (
    delete_completed_registration_staging,
)
from backend.app.services.storage_write_intents import (
    begin_registration_storage_write,
    mark_registration_staging_missing,
    mark_registration_staging_published,
    mark_registration_storage_published,
)
from backend.app.staging.exceptions import StagingObjectNotFoundError
from backend.app.staging.protocols import DurableStagingBackend
from backend.app.storage.protocols import StorageBackend
from backend.app.storage.types import StoredObjectMetadata

logger = get_logger(__name__)


class RegistrationWorkerOutcome(StrEnum):
    NO_WORK = "no_work"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    FAILED = "failed"
    NEEDS_ATTENTION = "needs_attention"
    QUARANTINED = "quarantined"
    LEASE_LOST = "lease_lost"


@dataclass(frozen=True, slots=True)
class RegistrationWorkerResult:
    operation_id: UUID | None
    outcome: RegistrationWorkerOutcome


class _LeaseLostError(RuntimeError):
    pass


class _QuarantinedError(RuntimeError):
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


def _storage_full_error() -> _RegistrationProcessingError:
    """Wait for space without using up an attempt: nothing is wrong with the file."""

    return _RegistrationProcessingError(
        RegistrationFailureDisposition.DEFERRED,
        "storage_capacity_unavailable",
        "The server has too little free storage. The file waits until there is space.",
    )


class FileRegistrationWorker:
    """Execute one durable file-registration operation at a time."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        staging: DurableStagingBackend,
        storage: StorageBackend,
        settings: Settings,
        worker_id: str,
        scanner: MalwareScanner | None = None,
    ) -> None:
        if (scanner is None) != (settings.malware_scanner == "disabled"):
            raise ValueError("The malware scanner does not match MALWARE_SCANNER.")
        self._scanner = scanner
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

            except _QuarantinedError:
                return RegistrationWorkerResult(
                    operation_id=claim.operation_id,
                    outcome=RegistrationWorkerOutcome.QUARANTINED,
                )
            except (
                _LeaseLostError,
                RegistrationCompletionLeaseLostError,
                RegistrationInspectionLeaseLostError,
            ):
                return RegistrationWorkerResult(
                    operation_id=claim.operation_id,
                    outcome=RegistrationWorkerOutcome.LEASE_LOST,
                )
            except RegistrationCompletionIntegrityError as error:
                return await self._record_failure(
                    claim,
                    error,
                    RegistrationFailureDisposition.INTEGRITY,
                    "completion_integrity_conflict",
                    "Registration completion failed an integrity check.",
                )
            except _RegistrationProcessingError as error:
                return await self._record_failure(
                    claim,
                    error,
                    error.disposition,
                    error.error_code,
                    error.error_message,
                )
            except Exception as error:
                return await self._record_failure(
                    claim,
                    error,
                    RegistrationFailureDisposition.RETRYABLE,
                    "registration_worker_error",
                    "File registration processing failed.",
                )

            await self._cleanup_completed_staging(claim)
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
            except Exception as error:
                lease_lost.set()
                logger.warning(
                    "Registration lease renewal failed",
                    extra={
                        "event": "registration_lease_renewal_failed",
                        "operation_id": str(claim.operation_id),
                        **describe_exception(error),
                    },
                )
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
        staging_error: _RegistrationProcessingError | None = None
        try:
            await self._verify_staged_object(claim, lease_lost)
        except _RegistrationProcessingError as error:
            staging_error = error
        else:
            # Nothing reaches permanent storage before its content is known to be acceptable.
            await self._inspect_content(claim, lease_lost, staged=True)

        existing = await self._inspect_existing_storage(
            claim,
            lease_lost,
            require_staging_ready=False,
        )
        if existing is not None:
            if staging_error is not None:
                await self._inspect_content(claim, lease_lost, staged=False)
            return existing

        if staging_error is not None:
            raise staging_error
        self._ensure_lease(lease_lost)

        try:
            verified = await self._storage.store_from_staging(
                self._staging,
                claim.staging_key,
                claim.storage_key,
                before_write=lambda: self._begin_storage_intent(claim, lease_lost),
                after_write=lambda: self._mark_storage_intent_published(claim),
            )
        except Exception as error:
            self._ensure_lease(lease_lost)
            recovered = await self._recover_publication(claim, lease_lost)
            if recovered is not None:
                return recovered
            if is_disk_full_error(error):
                raise _storage_full_error() from error

            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_publication_failed",
                "Permanent storage publication failed and no matching object was found.",
            ) from None

        self._ensure_lease(lease_lost)
        self._verify_storage_metadata(claim, verified)
        return verified

    async def _inspect_content(
        self, claim: RegistrationClaim, lease_lost: asyncio.Event, *, staged: bool
    ) -> None:
        """Classify and scan the verified content, unless an earlier attempt already did.

        Content is immutable and was just verified against the registered hash, so a saved clean
        verdict still describes it. A missing verdict is never taken as a clean one.
        """

        async with self._session_factory() as session:
            detected_format, scan_status = await load_scan_verdict(session, claim)
        if detected_format is not None and (
            self._scanner is None or scan_status == MalwareScanStatus.CLEAN
        ):
            return

        try:
            if staged:
                async with self._staging.consume_ready(claim.staging_key) as path:
                    inspection = await self._inspect_file(claim, path)
            else:
                # The staged copy is gone, so examine a private copy of the published object.
                with TemporaryDirectory(prefix="forgestruct-inspection-") as directory:
                    path = Path(directory) / "content"
                    await self._storage.copy_to(claim.storage_key, path)
                    inspection = await self._inspect_file(claim, path)
        except MalwareScanIncompleteError:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "malware_scan_incomplete",
                "The malware scanner could not examine the complete file.",
            ) from None
        except MalwareScannerUnavailableError:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.DEFERRED,
                "malware_scanner_unavailable",
                "The malware scanner is unavailable. The file waits until it can be scanned.",
            ) from None
        except _RegistrationProcessingError:
            raise
        except Exception as error:
            self._ensure_lease(lease_lost)
            if is_disk_full_error(error):
                raise _storage_full_error() from error
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "content_inspection_failed",
                "The file content could not be inspected.",
            ) from error

        self._ensure_lease(lease_lost)
        async with self._session_factory() as session:
            await record_registration_inspection(session, claim, inspection)
        if inspection.infected:
            logger.warning(
                "Malware detected; the registration was quarantined",
                extra={
                    "event": "registration_quarantined",
                    "operation_id": str(claim.operation_id),
                    "signature": inspection.scan.signature if inspection.scan else None,
                },
            )
            raise _QuarantinedError

    async def _inspect_file(self, claim: RegistrationClaim, path: Path) -> ContentInspection:
        scan = await self._scanner.scan(path) if self._scanner is not None else None
        if scan is not None and scan.sha256 != claim.sha256:
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.INTEGRITY,
                "staging_integrity_conflict",
                "The scanned content does not match the registration metadata.",
            )
        classification = None
        # No parser of ours opens a file that is known to be malicious.
        if scan is None or not scan.infected:
            classification = await asyncio.to_thread(
                classify_file, path, extension=claim.original_extension, settings=self._settings
            )
        return ContentInspection(classification=classification, scan=scan)

    async def _begin_storage_intent(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
        *,
        require_staging_ready: bool = True,
    ) -> None:
        self._ensure_lease(lease_lost)
        async with self._session_factory() as session:
            await begin_registration_storage_write(
                session,
                claim,
                require_staging_ready=require_staging_ready,
            )

    async def _mark_storage_intent_published(self, claim: RegistrationClaim) -> None:
        async with self._session_factory() as session:
            await mark_registration_storage_published(session, claim)

    async def _inspect_existing_storage(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
        *,
        require_staging_ready: bool = True,
    ) -> StoredObjectMetadata | None:
        try:
            verified = await self._storage.inspect_with_intent(
                claim.storage_key,
                before_write=lambda: self._begin_storage_intent(
                    claim,
                    lease_lost,
                    require_staging_ready=require_staging_ready,
                ),
                after_write=lambda: self._mark_storage_intent_published(claim),
            )
        except Exception:
            self._ensure_lease(lease_lost)
            raise _RegistrationProcessingError(
                RegistrationFailureDisposition.RETRYABLE,
                "storage_inspection_failed",
                "Permanent storage content could not be verified.",
            ) from None

        self._ensure_lease(lease_lost)
        if verified is None:
            return None
        self._verify_storage_metadata(claim, verified)
        return verified

    async def _verify_staged_object(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> None:
        try:
            metadata = await self._staging.inspect_with_intent(
                claim.staging_key,
                after_inspect=lambda metadata: self._mark_staging_intent_published(
                    claim.staging_key,
                    metadata.size_bytes,
                ),
                after_missing=lambda: self._mark_staging_intent_missing(claim.staging_key),
            )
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

    async def _mark_staging_intent_published(self, staging_key: str, size_bytes: int) -> None:
        async with self._session_factory() as session:
            await mark_registration_staging_published(
                session,
                staging_key,
                size_bytes=size_bytes,
            )

    async def _mark_staging_intent_missing(self, staging_key: str) -> None:
        incoming_size = await self._staging.incoming_size(staging_key)
        async with self._session_factory() as session:
            await mark_registration_staging_missing(
                session, staging_key, incoming_size=incoming_size
            )

    async def _cleanup_completed_staging(self, claim: RegistrationClaim) -> None:
        try:
            await delete_completed_registration_staging(
                self._session_factory,
                self._staging,
                claim.operation_id,
                claim.staging_key,
            )
        except Exception as error:
            logger.warning(
                "Completed registration staging cleanup was deferred",
                extra={
                    "event": "registration_staging_cleanup_deferred",
                    "operation_id": str(claim.operation_id),
                    **describe_exception(error),
                },
            )

    async def _recover_publication(
        self,
        claim: RegistrationClaim,
        lease_lost: asyncio.Event,
    ) -> StoredObjectMetadata | None:
        try:
            return await self._inspect_existing_storage(claim, lease_lost)
        except Exception:
            self._ensure_lease(lease_lost)
            return None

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
        error: Exception,
        disposition: RegistrationFailureDisposition,
        error_code: str,
        error_message: str,
    ) -> RegistrationWorkerResult:
        """Log the cause and persist a classified failure using the fenced transition."""

        logger.warning(
            "Registration operation attempt failed",
            extra={
                "event": "registration_operation_attempt_failed",
                "operation_id": str(claim.operation_id),
                "outcome": disposition.value,
                "error_code": error_code,
                **describe_exception(error),
            },
        )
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
                    deferred_delay_seconds=self._settings.malware_scan_retry_delay_seconds,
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
