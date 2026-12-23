from typing import Optional, Dict, List, Any, Type, TypeVar
from pydantic import BaseModel
from api.config import settings
from api.ai.schemas import AIProviderConfig, ProviderHealthResponse
from api.ai.providers.base import BaseLLMProvider, ProviderError, ProviderUnavailableError
from api.ai.providers.freeflow import FreeFlowProvider
from api.ai.providers.ollama import OllamaProvider
from api.ai.providers.gemini import GeminiProvider
from api.ai.providers.openrouter import OpenRouterProvider
from api.ai.providers.huggingface import HuggingFaceProvider
from api.ai.providers.mock import MockAIProvider

def get_provider(config: Optional[AIProviderConfig] = None) -> BaseLLMProvider:
    """
    Constructs and returns the configured LLM provider instance.
    Reads provider settings from explicit config argument or api.config.settings.ai.
    """
    prov_name = (
        (config.provider if config else None) or
        settings.ai.LLM_PROVIDER
    ).lower()

    timeout = config.timeout_seconds if config else settings.ai.LLM_TIMEOUT_SECONDS
    model = (config.model if config and config.model else None) or settings.ai.LLM_MODEL

    if prov_name in ("freeflow", "local"):
        base_url = (config.base_url if config and config.base_url else None) or settings.ai.FREEFLOW_API_URL
        return FreeFlowProvider(
            base_url=base_url,
            api_key=(config.api_key if config and config.api_key else None) or settings.ai.OPENAI_API_KEY,
            model=model,
            timeout_seconds=timeout
        )

    elif prov_name == "ollama":
        base_url = (config.base_url if config and config.base_url else None) or settings.ai.OLLAMA_API_URL
        return OllamaProvider(
            base_url=base_url,
            model=model,
            timeout_seconds=timeout
        )

    elif prov_name == "gemini":
        api_key = (config.api_key if config and config.api_key else None) or settings.ai.GEMINI_API_KEY
        return GeminiProvider(
            api_key=api_key,
            model=model or settings.ai.GEMINI_MODEL,
            timeout_seconds=timeout
        )

    elif prov_name in ("openai_compatible", "openai"):
        base_url = (config.base_url if config and config.base_url else None) or settings.ai.OPENAI_BASE_URL
        api_key = (config.api_key if config and config.api_key else None) or settings.ai.OPENAI_API_KEY
        return FreeFlowProvider(
            base_url=base_url,
            api_key=api_key,
            model=model or settings.ai.OPENAI_MODEL,
            timeout_seconds=timeout
        )

    elif prov_name == "openrouter":
        return OpenRouterProvider(
            api_key=config.api_key if config else None,
            backup_api_key=config.api_key_backup if config else None,
            model=model,
            base_url=config.base_url if config else None,
            timeout_seconds=timeout
        )

    elif prov_name in ("huggingface", "hf"):
        return HuggingFaceProvider(
            api_key=config.api_key if config else None,
            backup_api_key=config.api_key_backup if config else None,
            model=model,
            base_url=config.base_url if config else None,
            timeout_seconds=timeout
        )

    elif prov_name == "mock":
        if settings.ENVIRONMENT == "production":
            raise ProviderUnavailableError("Mock AI provider is strictly prohibited in production environments.")
        return MockAIProvider(timeout_seconds=timeout)

    # Invariant: Never silently substitute a mock provider for unrecognized configurations
    raise ProviderUnavailableError(f"Requested AI provider '{prov_name}' is not supported or recognized.")


def check_all_providers() -> Dict[str, ProviderHealthResponse]:
    """Inspects connectivity across all configured provider endpoints."""
    results = {}
    
    # 1. FreeFlow
    ff = FreeFlowProvider()
    results["freeflow"] = ff.health()

    # 2. Ollama
    ol = OllamaProvider()
    results["ollama"] = ol.health()

    # 3. Gemini
    gem = GeminiProvider()
    results["gemini"] = gem.health()

    # 4. Mock (truthfully marked as test_only / disabled in production)
    from api.config import settings
    if settings.ENVIRONMENT == "production":
        results["mock"] = ProviderHealthResponse(
            provider="mock",
            status="offline",
            message="Mock AI provider is strictly disabled in production.",
            models=[]
        )
    else:
        results["mock"] = ProviderHealthResponse(
            provider="mock",
            status="online",
            message="Mock AI provider available exclusively for isolated test fixtures.",
            models=["mock-grounded-v1"]
        )

    # 5. OpenRouter
    openrouter = OpenRouterProvider()
    results["openrouter"] = openrouter.health()

    # 6. HuggingFace
    hf = HuggingFaceProvider()
    results["huggingface"] = hf.health()

    return results


T = TypeVar("T", bound=BaseModel)


class FallbackChainProvider(BaseLLMProvider):
    """
    Executes completions across an ordered chain of free-tier providers:
    Gemini -> OpenRouter (primary + backup) -> Hugging Face (primary + backup).
    Fails over cleanly on 429 rate limits, auth failures, 5xx errors, and timeouts.
    """

    def __init__(self, providers: List[BaseLLMProvider], timeout_seconds: float = 25.0):
        super().__init__(name="fallback_chain", timeout_seconds=timeout_seconds)
        self.providers = providers
        self.last_provider_used: Optional[str] = None
        self.last_model_used: Optional[str] = None

    def health(self) -> ProviderHealthResponse:
        for p in self.providers:
            h = p.health()
            if h.status == "online":
                return h
        return ProviderHealthResponse(
            provider="fallback_chain",
            status="degraded",
            message="No configured free-tier AI provider is currently online.",
            models=[],
        )

    def list_models(self) -> List[str]:
        models: List[str] = []
        for p in self.providers:
            models.extend(p.list_models())
        return models

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        response_model: Optional[Type[T]] = None,
        max_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> Any:
        if not self.providers:
            raise ProviderUnavailableError("No AI providers are configured for failover.")
        errors: List[str] = []
        for p in self.providers:
            try:
                result = p.generate(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    response_model=response_model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                self.last_provider_used = p.name
                self.last_model_used = getattr(p, "model", None)
                return result
            except ProviderError as exc:
                errors.append(f"{p.name}: {exc}")
                continue
        raise ProviderUnavailableError(
            "All free-tier AI providers failed: " + " | ".join(errors)
        )


def get_free_tier_fallback_provider(timeout_seconds: float = 25.0) -> FallbackChainProvider:
    """
    Builds the ordered free-tier failover chain from environment settings:
    1. Gemini (GEMINI_API_KEY, GEMINI_MODEL)
    2. OpenRouter (OPENROUTER_API_KEY -> OPENROUTER_API_KEY_BACKUP, OPENROUTER_MODEL)
    3. Hugging Face (HUGGINGFACE_API_KEY -> HUGGINGFACE_API_KEY_BACKUP, HUGGINGFACE_MODEL)
    """
    capped = min(float(timeout_seconds), 25.0)
    chain: List[BaseLLMProvider] = []
    if settings.ai.GEMINI_API_KEY and settings.ai.GEMINI_API_KEY.strip():
        chain.append(GeminiProvider(timeout_seconds=capped))
    if (
        (settings.ai.OPENROUTER_API_KEY and settings.ai.OPENROUTER_API_KEY.strip())
        or (settings.ai.OPENROUTER_API_KEY_BACKUP and settings.ai.OPENROUTER_API_KEY_BACKUP.strip())
    ):
        chain.append(OpenRouterProvider(timeout_seconds=capped))
    if (
        (settings.ai.HUGGINGFACE_API_KEY and settings.ai.HUGGINGFACE_API_KEY.strip())
        or (settings.ai.HUGGINGFACE_API_KEY_BACKUP and settings.ai.HUGGINGFACE_API_KEY_BACKUP.strip())
    ):
        chain.append(HuggingFaceProvider(timeout_seconds=capped))
    return FallbackChainProvider(providers=chain, timeout_seconds=capped)
