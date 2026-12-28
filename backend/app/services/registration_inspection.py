"""Persist what a worker learned about a registration's content, fenced by its lease."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.enums import (
    FileRegistrationStatus,
    MalwareScanStatus,
    RegistrationEventAction,
)
from backend.app.models.file_registration_operation import FileRegistrationOperation
from backend.app.models.registration_event import RegistrationEvent
from backend.app.scanning.protocols import MalwareScanReport
from backend.app.services.file_classification import FileClassification
from backend.app.services.registration_claim import RegistrationClaim

MALWARE_DETECTED_ERROR_CODE = "malware_detected"


class RegistrationInspectionLeaseLostError(RuntimeError):
    """Raised when a worker no longer owns the registration it inspected."""


@dataclass(frozen=True, slots=True)
class ContentInspection:
    # None for infected content, which only the scanner may open.
    classification: FileClassification | None
    # None means that scanning is disabled, so nothing is known about malware.
    scan: MalwareScanReport | None

    @property
    def infected(self) -> bool:
        return self.scan is not None and self.scan.infected

    def values(self) -> dict[str, Any]:
        """Return the column values shared by registrations and file assets."""

        scan = self.scan
        status = MalwareScanStatus.NOT_SCANNED
        if scan is not None:
            status = MalwareScanStatus.INFECTED if scan.infected else MalwareScanStatus.CLEAN
        found = self.classification
        return {
            "detected_format": found.file_format if found is not None else None,
            "detected_media_type": found.media_type if found is not None else None,
            "file_category": found.category.value if found is not None else None,
            "extension_mismatch": found.extension_mismatch if found is not None else None,
            "scan_status": status,
            "scan_engine": scan.engine if scan is not None else None,
            "scan_signature": scan.signature if scan is not None else None,
            "scanned_at": func.clock_timestamp() if scan is not None else None,
        }


async def record_registration_inspection(
    session: AsyncSession,
    claim: RegistrationClaim,
    inspection: ContentInspection,
) -> None:
    """Save the result, and quarantine the registration in the same step if it is infected.

    A quarantined registration keeps its staged content and never gets a file asset, so no
    download, preview or processing path can reach it.
    """

    if session.in_transaction():
        raise RuntimeError("Recording an inspection requires an idle session.")
    values = inspection.values()
    if inspection.infected:
        values |= {
            "status": FileRegistrationStatus.QUARANTINED,
            "lease_owner": None,
            "lease_expires_at": None,
            "next_attempt_at": None,
            "last_error_code": MALWARE_DETECTED_ERROR_CODE,
            "last_error": "Malware was detected. The file is quarantined and not available.",
            "last_attempt_finished_at": func.clock_timestamp(),
        }
    async with session.begin():
        updated = await session.scalar(
            update(FileRegistrationOperation)
            .where(
                FileRegistrationOperation.id == claim.operation_id,
                FileRegistrationOperation.status == FileRegistrationStatus.PROCESSING,
                FileRegistrationOperation.lease_generation == claim.lease_generation,
                FileRegistrationOperation.lease_owner == claim.lease_owner,
                FileRegistrationOperation.lease_expires_at > func.clock_timestamp(),
            )
            .values(**values)
            .returning(FileRegistrationOperation.id)
        )
        if updated is None:
            raise RegistrationInspectionLeaseLostError(
                "Registration lease is expired or no longer owned by this worker."
            )
        if inspection.infected:
            session.add(
                RegistrationEvent(
                    operation_id=claim.operation_id,
                    project_id=claim.project_id,
                    action=RegistrationEventAction.QUARANTINED,
                    previous_status=FileRegistrationStatus.PROCESSING,
                    new_status=FileRegistrationStatus.QUARANTINED,
                    error_code=MALWARE_DETECTED_ERROR_CODE,
                    reason=inspection.scan.signature if inspection.scan is not None else None,
                )
            )


async def load_scan_verdict(
    session: AsyncSession, claim: RegistrationClaim
) -> tuple[str | None, MalwareScanStatus]:
    """Return the format and verdict that an earlier attempt already saved for this content."""

    row = (
        await session.execute(
            select(
                FileRegistrationOperation.detected_format,
                FileRegistrationOperation.scan_status,
            ).where(FileRegistrationOperation.id == claim.operation_id)
        )
    ).one_or_none()
    if row is None:
        raise RegistrationInspectionLeaseLostError("The registration no longer exists.")
    return row[0], row[1]
