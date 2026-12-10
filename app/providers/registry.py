from app.providers.base import (
    DuplicateProviderError,
    GenerationProvider,
    ProviderNotFoundError,
)
from app.providers.comfyui import ComfyUIProvider
from app.providers.mock import MockProvider
from app.providers.ollama import OllamaProvider


class ProviderRegistry:
    """In-memory registry for vendor-independent generation providers."""

    def __init__(self) -> None:
        self._providers: dict[str, GenerationProvider] = {}

    def register(self, provider: GenerationProvider) -> None:
        """Register a provider under its unique provider_id."""
        pid = provider.provider_id
        if pid in self._providers:
            raise DuplicateProviderError(
                f"Provider '{pid}' is already registered."
            )
        self._providers[pid] = provider

    def get(self, provider_id: str) -> GenerationProvider:
        """Retrieve a registered provider by identifier."""
        provider = self._providers.get(provider_id)
        if provider is None:
            raise ProviderNotFoundError(
                f"Provider '{provider_id}' is not registered."
            )
        return provider

    def list_providers(self) -> list[GenerationProvider]:
        """Return all registered providers in registration order."""
        return list(self._providers.values())


def build_default_registry() -> ProviderRegistry:
    """Build a registry populated with YUCI's built-in provider adapters."""
    registry = ProviderRegistry()
    registry.register(MockProvider())
    registry.register(ComfyUIProvider())
    registry.register(OllamaProvider())
    return registry
