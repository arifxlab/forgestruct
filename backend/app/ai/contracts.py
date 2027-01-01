from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AIAnalysisKind(StrEnum):
    FILE_INTELLIGENCE = "file_intelligence"
    PROJECT_INTELLIGENCE = "project_intelligence"
    RECONSTRUCTION_PLAN = "reconstruction_plan"


class FindingClassification(StrEnum):
    OBSERVED_FACT = "observed_fact"
    INFERENCE = "inference"


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_file_id: UUID
    label: str = Field(min_length=1, max_length=200)


class AIAnalysisFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    details: str = Field(min_length=1, max_length=1200)
    classification: FindingClassification
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[EvidenceReference] = Field(min_length=1, max_length=10)


class AIAnalysisRecommendation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    details: str = Field(min_length=1, max_length=1200)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[EvidenceReference] = Field(min_length=1, max_length=10)


class AIAnalysisResult(BaseModel):
    """Validated, evidence-backed output returned by an AI provider."""

    model_config = ConfigDict(extra="forbid")

    analysis_type: AIAnalysisKind
    summary: str = Field(min_length=1, max_length=2400)
    findings: list[AIAnalysisFinding] = Field(min_length=1, max_length=30)
    recommendations: list[AIAnalysisRecommendation] = Field(max_length=20)
    limitations: list[str] = Field(max_length=10)


class AIProviderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_type: AIAnalysisKind
    system_instruction: str = Field(min_length=1, max_length=4000)
    context_json: str = Field(min_length=1, max_length=1_048_576)
    max_output_tokens: int = Field(gt=0, le=8192)
    max_response_bytes: int = Field(gt=0, le=262144)


class AIUsageMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)


class AIProviderResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis: AIAnalysisResult
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)
    usage: AIUsageMetadata = Field(default_factory=AIUsageMetadata)


class AIRepairEdit(BaseModel):
    """Replace one exact passage of one file that was sent with the request."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=1024)
    find: str = Field(min_length=1, max_length=4000)
    replace: str = Field(max_length=4000)


class AIRepairProposal(BaseModel):
    """Untrusted edits. They take effect only after the repair policy and every gate pass."""

    model_config = ConfigDict(extra="forbid")

    edits: list[AIRepairEdit] = Field(min_length=1, max_length=20)
    explanation: str = Field(min_length=1, max_length=1200)


class AIRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system_instruction: str = Field(min_length=1, max_length=4000)
    context_json: str = Field(min_length=1, max_length=1_048_576)
    max_output_tokens: int = Field(gt=0, le=8192)
    max_response_bytes: int = Field(gt=0, le=262144)


class AIRepairResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal: AIRepairProposal
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)
    usage: AIUsageMetadata = Field(default_factory=AIUsageMetadata)
