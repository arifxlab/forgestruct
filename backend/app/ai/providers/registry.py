from collections.abc import Callable

from backend.app.ai.providers.base import AIProvider, AIProviderUnavailableError
from backend.app.ai.providers.gemini import GeminiProvider
from backend.app.ai.providers.mock import DeterministicMockProvider
from backend.app.core.config import Settings

ProviderFactory = Callable[[Settings], AIProvider]

PROVIDER_REGISTRY: dict[str, ProviderFactory] = {
    "gemini": GeminiProvider,
    "mock": lambda _settings: DeterministicMockProvider(),
}


def provider_diagnostics(settings: Settings) -> dict[str, object]:
    if settings.ai_provider == "none":
        return {
            "provider": "none",
            "model": None,
            "status": "disabled",
            "available": False,
            "configured": False,
        }
    if settings.ai_provider == "mock":
        return {
            "provider": "mock",
            "model": "deterministic-test-provider",
            "status": "configured",
            "available": True,
            "configured": True,
        }
    if settings.ai_provider == "gemini" and settings.gemini_api_key is None:
        return {
            "provider": "gemini",
            "model": settings.gemini_model,
            "status": "missing_credentials",
            "available": False,
            "configured": False,
        }
    return {
        "provider": settings.ai_provider,
        "model": settings.gemini_model,
        "status": "configured",
        "available": True,
        "configured": True,
    }


def create_ai_provider(settings: Settings) -> AIProvider:
    if not provider_diagnostics(settings)["available"]:
        raise AIProviderUnavailableError
    factory = PROVIDER_REGISTRY.get(settings.ai_provider)
    if factory is None:
        raise AIProviderUnavailableError
    return factory(settings)
