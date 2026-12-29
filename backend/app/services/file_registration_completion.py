from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import FileAssetStatus, FileRegistrationStatus, MalwareScanStatus
from backend.app.models.file_asset import FileAsset
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.services.storage_write_intents import attach_registration_intents
from backend.app.storage.types import StoredObjectMetadata


class RegistrationCompletionConfigurationError(ValueError):
    """Raised when verified storage metadata is invalid."""


class RegistrationCompletionTransactionError(RuntimeError):
    """Raised when the completion service does not own the transaction."""


class RegistrationCompletionLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns the registration lease."""


class RegistrationCompletionIntegrityError(RuntimeError):
    """Raised when permanent storage metadata or an existing asset conflicts."""


def _validate_verified_object(
    claim: RegistrationClaim,
    verified_object: StoredObjectMetadata,
) -> None:
    if not isinstance(verified_object, StoredObjectMetadata):
        raise RegistrationCompletionConfigurationError(
            "Verified object metadata must be a StoredObjectMetadata instance."
        )

    if (
        verified_object.storage_key != claim.storage_key
        or verified_object.size_bytes != claim.size_bytes
        or verified_object.sha256 != claim.sha256
    ):
        raise RegistrationCompletionIntegrityError(
            "Permanent storage metadata does not match the registration claim."
        )


def _validate_existing_asset(
    asset: FileAsset,
    claim: RegistrationClaim,
) -> None:
    expected_values = {
        "registration_operation_id": claim.operation_id,
        "project_id": claim.project_id,
        "ingestion_batch_id": claim.ingestion_batch_id,
        "original_filename": claim.original_filename,
        "original_extension": claim.original_extension,
        "declared_media_type": claim.declared_media_type,
        "size_bytes": claim.size_bytes,
        "sha256": claim.sha256,
        "storage_backend": claim.storage_backend,
        "storage_key": claim.storage_key,
        "status": FileAssetStatus.AVAILABLE,
    }

    for field, expected in expected_values.items():
        if getattr(asset, field) != expected:
            raise RegistrationCompletionIntegrityError(
                f"Completed registration asset has inconsistent {field}."
            )


async def complete_file_registration(
    session: AsyncSession,
    claim: RegistrationClaim,
    verified_object: StoredObjectMetadata,
) -> FileAsset:
    """Atomically complete a registration and create its file asset.

    Repeated calls return the existing asset only when the operation has
    already completed and the asset matches the original registration claim.
    """

    if session.in_transaction():
        raise RegistrationCompletionTransactionError(
            "Registration completion service requires ownership of the session transaction."
        )

    _validate_verified_object(claim, verified_object)

    async with session.begin():
        statement = (
            update(FileRegistrationOperation)
            .where(
                FileRegistrationOperation.id == claim.operation_id,
                FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING,
                FileRegistrationOperation.lease_generation == claim.lease_generation,
                FileRegistrationOperation.lease_owner == claim.lease_owner,
                FileRegistrationOperation.lease_expires_at > func.clock_timestamp(),
                FileRegistrationOperation.scan_status != MalwareScanStatus.INFECTED,
            )
            .values(
                status=FileRegistrationStatus.COMPLETED,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=None,
                last_error_code=None,
                last_error=None,
                last_attempt_finished_at=func.clock_timestamp(),
            )
            .returning(FileRegistrationOperation.id)
        )

        completed_operation_id = (await session.execute(statement)).scalar_one_or_none()

        if completed_operation_id is None:
            existing = await session.execute(
                select(FileRegistrationOperation, FileAsset)
                .outerjoin(
                    FileAsset,
                    FileAsset.registration_operation_id == FileRegistrationOperation.id,
                )
                .where(
                    FileRegistrationOperation.id == claim.operation_id,
                    FileRegistrationOperation.status == FileRegistrationStatus.COMPLETED,
                )
            )

            completed_record = existing.one_or_none()

            if completed_record is None:
                raise RegistrationCompletionLeaseLostError(
                    "Registration lease is expired or no longer owned by this worker."
                )

            operation, asset = completed_record

            if asset is None:
                raise RegistrationCompletionIntegrityError(
                    "Completed registration has no corresponding file asset."
                )

            _validate_existing_asset(asset, claim)

            if (
                operation.project_id != claim.project_id
                or operation.ingestion_batch_id != claim.ingestion_batch_id
                or operation.original_filename != claim.original_filename
                or operation.original_extension != claim.original_extension
                or operation.declared_media_type != claim.declared_media_type
                or operation.storage_backend != claim.storage_backend
                or operation.storage_key != claim.storage_key
                or operation.size_bytes != claim.size_bytes
                or operation.sha256 != claim.sha256
            ):
                raise RegistrationCompletionIntegrityError(
                    "Completed registration operation conflicts with the original claim."
                )

            return asset

        created_operation = await session.get(
            FileRegistrationOperation,
            completed_operation_id,
        )

        if created_operation is None:
            raise RegistrationCompletionIntegrityError(
                "Completed registration operation could not be retrieved."
            )

        asset = FileAsset(
            registration_operation_id=created_operation.id,
            project_id=created_operation.project_id,
            ingestion_batch_id=created_operation.ingestion_batch_id,
            original_filename=created_operation.original_filename,
            original_extension=created_operation.original_extension,
            declared_media_type=created_operation.declared_media_type,
            size_bytes=created_operation.size_bytes,
            sha256=created_operation.sha256,
            storage_backend=created_operation.storage_backend,
            storage_key=created_operation.storage_key,
            relative_path=created_operation.relative_path,
            detected_format=created_operation.detected_format,
            detected_media_type=created_operation.detected_media_type,
            file_category=created_operation.file_category,
            extension_mismatch=created_operation.extension_mismatch,
            scan_status=created_operation.scan_status,
            scan_engine=created_operation.scan_engine,
            scan_signature=created_operation.scan_signature,
            scanned_at=created_operation.scanned_at,
            status=FileAssetStatus.AVAILABLE,
        )

        session.add(asset)
        await session.flush()
        await attach_registration_intents(session, created_operation, asset.id)

        return asset
