from typing import Protocol

from backend.app.ai.contracts import (
    AIProviderRequest,
    AIProviderResponse,
    AIRepairRequest,
    AIRepairResponse,
)


class AIProviderError(RuntimeError):
    """Normalized provider failure safe for persistence and operator display."""

    def __init__(self, error_code: str, *, retryable: bool) -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.retryable = retryable


class AIProviderUnavailableError(AIProviderError):
    def __init__(self) -> None:
        super().__init__("AI_PROVIDER_UNAVAILABLE", retryable=False)


class AIProvider(Protocol):
    provider_id: str

    async def analyze(self, request: AIProviderRequest) -> AIProviderResponse: ...

    async def repair(self, request: AIRepairRequest) -> AIRepairResponse: ...
