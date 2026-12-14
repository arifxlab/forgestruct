from dataclasses import dataclass
from uuid import UUID

from backend.app.models.enums import ProcessingOperationType


@dataclass(frozen=True, slots=True)
class ExtractionProvenance:
    """Immutable provenance captured when a worker completes an extraction."""

    file_asset_id: UUID
    processing_operation_id: UUID
    source_sha256: str
    extractor_version: str


PDF_EXTRACTOR_VERSION = "1.0"
DOCX_EXTRACTOR_VERSION = "1.0"
XLSX_EXTRACTOR_VERSION = "1.0"
CSV_EXTRACTOR_VERSION = "1.0"
TXT_EXTRACTOR_VERSION = "1.0"

EXTRACTOR_VERSIONS = {
    ProcessingOperationType.PDF_EXTRACTION: PDF_EXTRACTOR_VERSION,
    ProcessingOperationType.DOCX_EXTRACTION: DOCX_EXTRACTOR_VERSION,
    ProcessingOperationType.XLSX_EXTRACTION: XLSX_EXTRACTOR_VERSION,
    ProcessingOperationType.CSV_EXTRACTION: CSV_EXTRACTOR_VERSION,
    ProcessingOperationType.TXT_EXTRACTION: TXT_EXTRACTOR_VERSION,
}
