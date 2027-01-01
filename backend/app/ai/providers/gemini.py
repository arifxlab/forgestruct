import asyncio
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

from backend.app.ai.contracts import (
    AIAnalysisResult,
    AIProviderRequest,
    AIProviderResponse,
    AIRepairProposal,
    AIRepairRequest,
    AIRepairResponse,
    AIUsageMetadata,
)
from backend.app.ai.providers.base import AIProviderError
from backend.app.core.config import Settings

_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "analysis_type": {
            "type": "string",
            "enum": ["file_intelligence", "project_intelligence", "reconstruction_plan"],
        },
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "details": {"type": "string"},
                    "classification": {
                        "type": "string",
                        "enum": ["observed_fact", "inference"],
                    },
                    "confidence": {"type": "number"},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source_file_id": {"type": "string"},
                                "label": {"type": "string"},
                            },
                            "required": ["source_file_id", "label"],
                        },
                    },
                },
                "required": ["title", "details", "classification", "confidence", "evidence"],
            },
        },
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "details": {"type": "string"},
                    "confidence": {"type": "number"},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source_file_id": {"type": "string"},
                                "label": {"type": "string"},
                            },
                            "required": ["source_file_id", "label"],
                        },
                    },
                },
                "required": ["title", "details", "confidence", "evidence"],
            },
        },
        "limitations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["analysis_type", "summary", "findings", "recommendations", "limitations"],
}
_REPAIR_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "edits": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "find": {"type": "string"},
                    "replace": {"type": "string"},
                },
                "required": ["path", "find", "replace"],
            },
        },
        "explanation": {"type": "string"},
    },
    "required": ["edits", "explanation"],
}


class GeminiProvider:
    """Google Gemini Interactions API adapter using its documented REST interface."""

    provider_id = "gemini"

    def __init__(self, settings: Settings) -> None:
        self._api_key = (
            settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key is not None
            else None
        )
        self._model = settings.gemini_model
        self._timeout_seconds = settings.ai_request_timeout_seconds

    async def analyze(self, request: AIProviderRequest) -> AIProviderResponse:
        analysis, model, usage = await self._generate(request, _RESPONSE_SCHEMA, AIAnalysisResult)
        return AIProviderResponse(
            analysis=analysis, provider=self.provider_id, model=model, usage=usage
        )

    async def repair(self, request: AIRepairRequest) -> AIRepairResponse:
        proposal, model, usage = await self._generate(request, _REPAIR_SCHEMA, AIRepairProposal)
        return AIRepairResponse(
            proposal=proposal, provider=self.provider_id, model=model, usage=usage
        )

    async def _generate[Result: BaseModel](
        self,
        request: AIProviderRequest | AIRepairRequest,
        schema: dict[str, object],
        result_type: type[Result],
    ) -> tuple[Result, str, AIUsageMetadata]:
        if not self._api_key:
            raise AIProviderError("AI_PROVIDER_UNAVAILABLE", retryable=False)

        payload = {
            "model": self._model,
            "store": False,
            "system_instruction": request.system_instruction,
            "input": request.context_json,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            "generation_config": {
                "max_output_tokens": request.max_output_tokens,
                "temperature": 0.1,
            },
        }
        encoded_payload = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        try:
            response_body = await asyncio.wait_for(
                asyncio.to_thread(
                    self._post,
                    encoded_payload,
                    request.max_response_bytes,
                ),
                timeout=self._timeout_seconds + 1.0,
            )
        except TimeoutError:
            raise AIProviderError("AI_PROVIDER_TIMEOUT", retryable=True) from None

        try:
            response = json.loads(response_body)
            if not isinstance(response, dict):
                raise TypeError
            response_status = response.get("status")
            if response_status != "completed":
                if response_status in {"queued", "in_progress"}:
                    raise AIProviderError("AI_RESPONSE_INCOMPLETE", retryable=True)
                raise AIProviderError("AI_INVALID_RESPONSE", retryable=False)
            output_text = _interaction_output_text(response)
            if len(output_text.encode("utf-8")) > request.max_response_bytes:
                raise AIProviderError("AI_RESPONSE_TOO_LARGE", retryable=False)
            result = result_type.model_validate_json(output_text)
            usage_data = response.get("usage", {})
            if not isinstance(usage_data, dict):
                usage_data = {}
            usage = AIUsageMetadata(
                input_tokens=_optional_int(usage_data.get("total_input_tokens")),
                output_tokens=_optional_int(usage_data.get("total_output_tokens")),
            )
            model = response.get("model")
            return result, model if isinstance(model, str) else self._model, usage
        except AIProviderError:
            raise
        except (json.JSONDecodeError, KeyError, TypeError, ValidationError):
            raise AIProviderError("AI_INVALID_RESPONSE", retryable=False) from None

    def _post(self, payload: bytes, max_response_bytes: int) -> bytes:
        if not self._api_key:
            raise AIProviderError("AI_PROVIDER_UNAVAILABLE", retryable=False)
        request = Request(
            _INTERACTIONS_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                response_body = response.read(max_response_bytes + 1)
        except HTTPError as error:
            error_body = error.read(4096)
            raise _http_error(error.code, error_body) from None
        except TimeoutError:
            raise AIProviderError("AI_PROVIDER_TIMEOUT", retryable=True) from None
        except URLError:
            raise AIProviderError("AI_PROVIDER_UNAVAILABLE", retryable=True) from None
        except OSError:
            raise AIProviderError("AI_PROVIDER_UNAVAILABLE", retryable=True) from None

        if not isinstance(response_body, bytes):
            raise AIProviderError("AI_INVALID_RESPONSE", retryable=False)
        body = response_body
        if len(body) > max_response_bytes:
            raise AIProviderError("AI_RESPONSE_TOO_LARGE", retryable=False)
        return body


def _http_error(status_code: int, body: bytes) -> AIProviderError:
    try:
        document = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        document = {}
    error = document.get("error", {}) if isinstance(document, dict) else {}
    if not isinstance(error, dict):
        error = {}
    message = str(error.get("message", "")).lower()
    provider_status = str(error.get("status", "")).upper()

    if status_code in (401, 403):
        return AIProviderError("AI_AUTHENTICATION_FAILED", retryable=False)
    if status_code == 429:
        if provider_status == "QUOTA_EXCEEDED" or any(
            word in message for word in ("quota", "billing", "resource exhausted")
        ):
            return AIProviderError("AI_QUOTA_EXHAUSTED", retryable=False)
        return AIProviderError("AI_RATE_LIMITED", retryable=True)
    if status_code in (408, 500, 502, 503, 504):
        return AIProviderError("AI_PROVIDER_UNAVAILABLE", retryable=True)
    if status_code == 400:
        return AIProviderError("AI_INVALID_REQUEST", retryable=False)
    return AIProviderError("AI_PROVIDER_REJECTED", retryable=False)


def _interaction_output_text(response: object) -> str:
    if not isinstance(response, dict):
        raise TypeError
    output_text = response.get("output_text")
    if isinstance(output_text, str) and output_text:
        return output_text
    steps = response.get("steps")
    if isinstance(steps, list):
        for step in reversed(steps):
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            content = step.get("content")
            if isinstance(content, list):
                text = "".join(
                    item.get("text", "")
                    for item in content
                    if isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                )
                if text:
                    return text
    raise KeyError("model_output")


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
