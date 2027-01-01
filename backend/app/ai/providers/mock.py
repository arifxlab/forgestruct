import json
from uuid import UUID

from backend.app.ai.contracts import (
    AIAnalysisFinding,
    AIAnalysisResult,
    AIProviderRequest,
    AIProviderResponse,
    AIRepairRequest,
    AIRepairResponse,
    AIUsageMetadata,
    EvidenceReference,
    FindingClassification,
)
from backend.app.ai.providers.base import AIProviderError


class DeterministicMockProvider:
    """Predictable, network-free provider intended for tests and local verification."""

    provider_id = "mock"

    async def analyze(self, request: AIProviderRequest) -> AIProviderResponse:
        context = json.loads(request.context_json)
        sources = context.get("sources", [])
        source_id = UUID(sources[0]["source_file_id"])
        result = AIAnalysisResult(
            analysis_type=request.analysis_type,
            summary="Deterministic mock analysis based on the selected source metadata.",
            findings=[
                AIAnalysisFinding(
                    title="Selected source received",
                    details="The selected source metadata was included in this analysis request.",
                    classification=FindingClassification.OBSERVED_FACT,
                    confidence=1.0,
                    evidence=[
                        EvidenceReference(
                            source_file_id=source_id,
                            label="Selected source metadata",
                        )
                    ],
                )
            ],
            recommendations=[],
            limitations=["This result came from the deterministic test provider."],
        )
        return AIProviderResponse(
            analysis=result,
            provider=self.provider_id,
            model="deterministic-test-provider",
            usage=AIUsageMetadata(input_tokens=0, output_tokens=0),
        )

    async def repair(self, request: AIRepairRequest) -> AIRepairResponse:
        """A fixed answer cannot repair unknown code, so the mock always declines."""

        raise AIProviderError("AI_REPAIR_UNSUPPORTED", retryable=False)
