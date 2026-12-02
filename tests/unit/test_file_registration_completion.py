from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from backend.app.models.enums import FileAssetStatus
from backend.app.services.file_registration_completion import (
    RegistrationCompletionConfigurationError,
    RegistrationCompletionIntegrityError,
    RegistrationCompletionLeaseLostError,
    RegistrationCompletionTransactionError,
    complete_file_registration,
)
from backend.app.services.registration_claim import RegistrationClaim
from backend.app.storage.types import StoredObjectMetadata
from sqlalchemy.ext.asyncio import AsyncSession


def make_completed_operation(
    claim: RegistrationClaim,
    **overrides: object,
) -> SimpleNamespace:
    values: dict[str, object] = {
        "project_id": claim.project_id,
        "ingestion_batch_id": claim.ingestion_batch_id,
        "original_filename": claim.original_filename,
        "original_extension": claim.original_extension,
        "declared_media_type": claim.declared_media_type,
        "storage_backend": claim.storage_backend,
        "storage_key": claim.storage_key,
        "size_bytes": claim.size_bytes,
        "sha256": claim.sha256,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_existing_asset(
    claim: RegistrationClaim,
    **overrides: object,
) -> SimpleNamespace:
    values: dict[str, object] = {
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
    values.update(overrides)
    return SimpleNamespace(**values)


def make_replay_session(completed_record: tuple[object, object] | None) -> Mock:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = False
    transaction = MagicMock()
    transaction.__aenter__ = AsyncMock(return_value=None)
    transaction.__aexit__ = AsyncMock(return_value=False)
    session.begin.return_value = transaction
    session.execute = AsyncMock(
        side_effect=[
            Mock(scalar_one_or_none=Mock(return_value=None)),
            Mock(one_or_none=Mock(return_value=completed_record)),
        ]
    )
    return session


def make_verified_object(claim: RegistrationClaim) -> StoredObjectMetadata:
    return StoredObjectMetadata(
        storage_key=claim.storage_key,
        size_bytes=claim.size_bytes,
        sha256=claim.sha256,
    )


def make_claim() -> RegistrationClaim:
    return RegistrationClaim(
        operation_id=uuid4(),
        project_id=uuid4(),
        ingestion_batch_id=None,
        staging_key=str(uuid4()),
        original_filename="completion-test.pdf",
        original_extension=".pdf",
        declared_media_type="application/pdf",
        size_bytes=128,
        sha256="a" * 64,
        storage_backend="local",
        storage_key=str(uuid4()),
        attempt_count=1,
        lease_generation=1,
        lease_owner="worker-test",
        lease_expires_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_rejects_invalid_verified_object_type() -> None:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = False

    with pytest.raises(RegistrationCompletionConfigurationError):
        await complete_file_registration(
            session,
            make_claim(),
            Mock(),
        )

    session.begin.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("storage_key", "different-key"),
        ("size_bytes", 256),
        ("sha256", "b" * 64),
    ],
)
async def test_rejects_mismatched_verified_storage_metadata(
    field: str,
    value: str | int,
) -> None:
    claim = make_claim()

    metadata_values: dict[str, str | int] = {
        "storage_key": claim.storage_key,
        "size_bytes": claim.size_bytes,
        "sha256": claim.sha256,
    }
    metadata_values[field] = value

    metadata = StoredObjectMetadata(**metadata_values)

    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = False

    with pytest.raises(RegistrationCompletionIntegrityError):
        await complete_file_registration(session, claim, metadata)

    session.begin.assert_not_called()


@pytest.mark.asyncio
async def test_refuses_existing_session_transaction() -> None:
    session = Mock(spec=AsyncSession)
    session.in_transaction.return_value = True

    with pytest.raises(RegistrationCompletionTransactionError):
        await complete_file_registration(
            session,
            make_claim(),
            StoredObjectMetadata(
                storage_key="unused",
                size_bytes=0,
                sha256="0" * 64,
            ),
        )

    session.begin.assert_not_called()


@pytest.mark.asyncio
async def test_replay_reports_lease_lost_when_operation_is_not_completed() -> None:
    claim = make_claim()
    session = make_replay_session(None)

    with pytest.raises(RegistrationCompletionLeaseLostError):
        await complete_file_registration(session, claim, make_verified_object(claim))


@pytest.mark.asyncio
async def test_replay_reports_integrity_error_when_completed_operation_has_no_asset() -> None:
    claim = make_claim()
    operation = make_completed_operation(claim)
    session = make_replay_session((operation, None))

    with pytest.raises(
        RegistrationCompletionIntegrityError,
        match="Completed registration has no corresponding file asset",
    ):
        await complete_file_registration(session, claim, make_verified_object(claim))


@pytest.mark.asyncio
async def test_replay_returns_matching_existing_asset() -> None:
    claim = make_claim()
    operation = make_completed_operation(claim)
    asset = make_existing_asset(claim)
    session = make_replay_session((operation, asset))

    result = await complete_file_registration(session, claim, make_verified_object(claim))

    assert result is asset


@pytest.mark.asyncio
async def test_replay_reports_integrity_error_for_inconsistent_asset() -> None:
    claim = make_claim()
    operation = make_completed_operation(claim)
    asset = make_existing_asset(claim, sha256="b" * 64)
    session = make_replay_session((operation, asset))

    with pytest.raises(RegistrationCompletionIntegrityError):
        await complete_file_registration(session, claim, make_verified_object(claim))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("original_filename", "different-name.pdf"),
        ("original_extension", ".txt"),
        ("declared_media_type", "text/plain"),
    ],
)
async def test_replay_reports_integrity_error_for_inconsistent_original_metadata(
    field: str,
    value: str,
) -> None:
    claim = make_claim()
    operation = make_completed_operation(claim, **{field: value})
    asset = make_existing_asset(claim)
    session = make_replay_session((operation, asset))

    with pytest.raises(RegistrationCompletionIntegrityError):
        await complete_file_registration(session, claim, make_verified_object(claim))
