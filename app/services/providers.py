from typing import Any
from app.providers.base import GenerationProvider, ProviderNotFoundError
from app.providers.registry import ProviderRegistry, build_default_registry


def _serialize_provider(provider: GenerationProvider) -> dict[str, Any]:
    info = provider.info()
    availability = provider.check_availability()
    return {
        "provider_id": info.provider_id,
        "display_name": info.display_name,
        "description": info.description,
        "capabilities": [cap.value for cap in info.capabilities],
        "available": availability.available,
        "configured": availability.configured,
        "availability_reason": availability.reason,
    }


def list_providers(registry: ProviderRegistry | None = None) -> list[dict[str, Any]]:
    """Return discovery metadata and availability for all registered providers."""
    active_registry = registry or build_default_registry()
    return [_serialize_provider(p) for p in active_registry.list_providers()]


def get_provider(
    provider_id: str, registry: ProviderRegistry | None = None
) -> dict[str, Any]:
    """Return discovery metadata and availability for a single provider."""
    active_registry = registry or build_default_registry()
    try:
        provider = active_registry.get(provider_id)
    except ProviderNotFoundError:
        raise
    return _serialize_provider(provider)
