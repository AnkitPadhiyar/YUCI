from app.core.config import get_ollama_endpoint, get_provider_timeout_seconds
from app.providers.base import (
    GenerationProvider,
    GenerationRequest,
    GenerationResult,
    ProviderAvailability,
    ProviderCapability,
    ProviderExecutionError,
    ProviderInfo,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.providers.http_probe import probe_http_endpoint


class OllamaProvider(GenerationProvider):
    """Adapter structure for Ollama local LLM/multimodal inference (execution deferred)."""

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._endpoint_override = endpoint
        self._timeout_override = timeout_seconds

    @property
    def provider_id(self) -> str:
        return "ollama"

    def _endpoint(self) -> str | None:
        if self._endpoint_override is not None:
            return self._endpoint_override.strip() or None
        return get_ollama_endpoint()

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            provider_id=self.provider_id,
            display_name="Ollama",
            capabilities=[ProviderCapability.TEXT, ProviderCapability.MULTIMODAL],
            description="Local Ollama text and multimodal inference provider.",
        )

    def check_availability(self) -> ProviderAvailability:
        endpoint = self._endpoint()
        if not endpoint:
            return ProviderAvailability(
                available=False,
                configured=False,
                reason="Ollama endpoint is not configured.",
            )

        timeout = (
            self._timeout_override
            if self._timeout_override is not None
            else get_provider_timeout_seconds()
        )
        reachable, reason = probe_http_endpoint(endpoint, "/api/tags", timeout)
        return ProviderAvailability(
            available=reachable,
            configured=True,
            reason=reason,
        )

    def generate(self, request: GenerationRequest) -> GenerationResult:
        if not self.supports(request.capability):
            raise UnsupportedCapabilityError(
                f"Provider '{self.provider_id}' does not support capability '{request.capability.value}'."
            )
        availability = self.check_availability()
        if not availability.available:
            raise ProviderUnavailableError(
                availability.reason or "Ollama provider is unavailable."
            )
        raise ProviderExecutionError(
            "Ollama inference execution is not enabled in Phase 1.3."
        )
