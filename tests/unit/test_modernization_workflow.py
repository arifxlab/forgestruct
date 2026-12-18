from __future__ import annotations

import pytest
from backend.app.schemas.modernization import ModernizationRunCreate
from pydantic import ValidationError


def test_partial_baseline_requires_explicit_acknowledgment_and_exact_codes() -> None:
    codes = ["UNSUPPORTED_PAGE", "UNKNOWN_FORM_FLOW"]
    payload = ModernizationRunCreate(
        reconstruction_job_id="fcae1363-5da4-4fcb-a7a5-82748e0b3674",
        input_revision_id="c4dfd3a6-c3f2-4cad-805b-e1b7c260f7e9",
        acknowledge_partial_baseline=True,
        acknowledged_limitation_codes=codes,
    )

    assert payload.acknowledge_partial_baseline is True
    assert payload.acknowledged_limitation_codes == codes

    with pytest.raises(ValidationError, match="requires its limitation codes"):
        ModernizationRunCreate(
            reconstruction_job_id="fcae1363-5da4-4fcb-a7a5-82748e0b3674",
            input_revision_id="c4dfd3a6-c3f2-4cad-805b-e1b7c260f7e9",
            acknowledge_partial_baseline=True,
        )


def test_partial_baseline_acknowledgment_rejects_duplicate_or_blank_codes() -> None:
    base = {
        "reconstruction_job_id": "fcae1363-5da4-4fcb-a7a5-82748e0b3674",
        "input_revision_id": "c4dfd3a6-c3f2-4cad-805b-e1b7c260f7e9",
        "acknowledge_partial_baseline": True,
    }
    with pytest.raises(ValidationError, match="unique"):
        ModernizationRunCreate(
            **base,
            acknowledged_limitation_codes=["UNKNOWN_FORM_FLOW", "UNKNOWN_FORM_FLOW"],
        )
    with pytest.raises(ValidationError, match="non-empty"):
        ModernizationRunCreate(**base, acknowledged_limitation_codes=[" "])


def test_successful_baseline_cannot_include_partial_acknowledgment() -> None:
    with pytest.raises(ValidationError, match="vice versa"):
        ModernizationRunCreate(
            reconstruction_job_id="fcae1363-5da4-4fcb-a7a5-82748e0b3674",
            input_revision_id="c4dfd3a6-c3f2-4cad-805b-e1b7c260f7e9",
            acknowledged_limitation_codes=["UNKNOWN_FORM_FLOW"],
        )
