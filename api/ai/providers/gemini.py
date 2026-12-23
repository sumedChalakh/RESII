import time
from typing import Optional, List, Dict, Any, Type, TypeVar
import httpx
from pydantic import BaseModel
from api.config import settings
from api.ai.providers.base import (
    BaseLLMProvider,
    ProviderError,
    ProviderUnavailableError,
    ProviderTimeoutError,
    InvalidResponseError,
    ModelNotFoundError,
    ProviderAuthenticationError,
    extract_json_from_text,
)
from api.ai.schemas import ProviderHealthResponse

T = TypeVar("T", bound=BaseModel)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_MAX_FREE_TIER_TIMEOUT_SECONDS = 25.0


class GeminiProvider(BaseLLMProvider):
    """
    Lightweight REST adapter for the Google Gemini API via httpx.
    Uses GEMINI_API_KEY and GEMINI_MODEL strictly from environment configuration
    with capped timeouts and clean error classification for automatic failover.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ):
        raw_timeout = timeout_seconds if timeout_seconds is not None else settings.ai.LLM_TIMEOUT_SECONDS
        capped_timeout = min(float(raw_timeout), _MAX_FREE_TIER_TIMEOUT_SECONDS)
        super().__init__(name="gemini", timeout_seconds=capped_timeout)
        self.api_key = api_key if api_key is not None else settings.ai.GEMINI_API_KEY
        self.model = (model or settings.ai.GEMINI_MODEL or "gemini-2.5-flash").replace("models/", "")

    def health(self) -> ProviderHealthResponse:
        if not self.api_key or not self.api_key.strip():
            return ProviderHealthResponse(
                provider="gemini",
                status="not_configured",
                message="GEMINI_API_KEY is not set.",
                models=[],
            )

        start = time.time()
        try:
            with httpx.Client(timeout=settings.ai.LLM_HEALTH_TIMEOUT_SECONDS) as client:
                res = client.get(f"{_GEMINI_API_BASE}/models", params={"key": self.api_key.strip()})
                latency = round((time.time() - start) * 1000, 2)
                if res.status_code == 200:
                    data = res.json()
                    models = [
                        m["name"].replace("models/", "")
                        for m in data.get("models", [])
                        if "generateContent" in m.get("supportedGenerationMethods", [])
                    ]
                    return ProviderHealthResponse(
                        provider="gemini",
                        status="online",
                        latency_ms=latency,
                        message=f"Connected to Gemini API ({len(models)} models discovered).",
                        models=models[:15] or [self.model],
                    )
                if res.status_code in (401, 403):
                    return ProviderHealthResponse(
                        provider="gemini",
                        status="offline",
                        latency_ms=latency,
                        message="Gemini authentication failed (invalid or unauthorized API key).",
                        models=[],
                    )
                if res.status_code == 429:
                    return ProviderHealthResponse(
                        provider="gemini",
                        status="degraded",
                        latency_ms=latency,
                        message="Gemini rate limit reached (HTTP 429).",
                        models=[],
                    )
                return ProviderHealthResponse(
                    provider="gemini",
                    status="degraded",
                    latency_ms=latency,
                    message=f"Gemini returned HTTP {res.status_code}.",
                    models=[],
                )
        except Exception as e:
            return ProviderHealthResponse(
                provider="gemini",
                status="offline",
                message=f"Gemini API connection error: {type(e).__name__}",
                models=[],
            )

    def list_models(self) -> List[str]:
        if not self.api_key or not self.api_key.strip():
            return []
        health = self.health()
        return health.models or [self.model]

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        response_model: Optional[Type[T]] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> Any:
        if not self.api_key or not self.api_key.strip():
            raise ProviderAuthenticationError("GEMINI_API_KEY is not configured.")

        gen_config: Dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if response_model is not None:
            gen_config["responseMimeType"] = "application/json"

        payload: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_config,
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        url = f"{_GEMINI_API_BASE}/models/{self.model}:generateContent"
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                res = client.post(url, params={"key": self.api_key.strip()}, json=payload)

            if res.status_code in (401, 403):
                raise ProviderAuthenticationError(f"Gemini authentication failed (HTTP {res.status_code}).")
            if res.status_code == 404:
                raise ModelNotFoundError(f"Requested Gemini model '{self.model}' not found.")
            if res.status_code == 429:
                raise ProviderUnavailableError("Gemini rate limit or quota exceeded (HTTP 429).")
            if res.status_code >= 500:
                raise ProviderUnavailableError(f"Gemini server error (HTTP {res.status_code}).")
            if res.status_code != 200:
                raise ProviderError(f"Gemini request failed with HTTP {res.status_code}.")

            data = res.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise InvalidResponseError("Gemini returned empty candidates.")
            parts = candidates[0].get("content", {}).get("parts") or []
            raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            if not raw_text:
                raise InvalidResponseError("Gemini returned empty content.")

            if response_model is not None:
                parsed_json = extract_json_from_text(raw_text)
                return response_model.model_validate(parsed_json)
            return raw_text

        except httpx.TimeoutException:
            raise ProviderTimeoutError(f"Gemini completion timed out after {self.timeout_seconds}s.")
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ProviderUnavailableError("Failed to connect to Gemini API endpoint.")
        except (ProviderError, ModelNotFoundError, InvalidResponseError):
            raise
        except Exception as e:
            raise ProviderError(f"Gemini generation failed: {type(e).__name__}")
