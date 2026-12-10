from abc import ABC, abstractmethod
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class ProviderCapability(str, Enum):
    """Supported AI generation modalities."""

    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    MULTIMODAL = "multimodal"


class ProviderError(Exception):
    """Base exception for all provider-related errors."""


class ProviderNotFoundError(ProviderError):
    """Raised when a requested provider ID is not registered."""


class DuplicateProviderError(ProviderError):
    """Raised when attempting to register a provider ID that already exists."""


class ProviderUnavailableError(ProviderError):
    """Raised when a provider is unconfigured or unreachable."""


class ProviderExecutionError(ProviderError):
    """Raised when a provider fails during generation."""


class UnsupportedCapabilityError(ProviderError):
    """Raised when a provider does not support the requested capability."""


class ProviderInfo(BaseModel):
    """Static identity and capability metadata for a provider."""

    provider_id: str = Field(description="Unique provider identifier.")
    display_name: str = Field(description="Human-readable provider name.")
    capabilities: list[ProviderCapability] = Field(
        description="Modalities supported by this provider."
    )
    description: str = Field(default="", description="Summary of the provider.")


class ProviderAvailability(BaseModel):
    """Runtime readiness status of a provider."""

    available: bool = Field(description="Whether the provider is currently ready.")
    configured: bool = Field(description="Whether required configuration is present.")
    reason: str | None = Field(
        default=None, description="Diagnostic explanation of availability state."
    )


class GenerationRequest(BaseModel):
    """Standardized, vendor-independent generation request."""

    shot_id: str = Field(min_length=1, description="Target shot identifier.")
    model: str = Field(min_length=1, description="Model identifier for the provider.")
    prompt: str = Field(min_length=1, description="Generation prompt text.")
    capability: ProviderCapability = Field(
        description="Requested generation modality."
    )
    parameters: dict[str, Any] = Field(
        default_factory=dict, description="Provider-specific generation parameters."
    )


class GenerationResult(BaseModel):
    """Standardized generation outcome returned by a provider."""

    provider_id: str = Field(description="Provider that handled the request.")
    model: str = Field(description="Model identifier used.")
    capability: ProviderCapability = Field(description="Modality produced.")
    status: str = Field(description="Standardized result status.")
    output_path: str | None = Field(
        default=None, description="Path to generated media artifact, if any."
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Structured provider result metadata."
    )
    simulated: bool = Field(
        default=False,
        description="True when the result is a simulation rather than real media.",
    )


class GenerationProvider(ABC):
    """Abstract contract that every YUCI generation provider must implement."""

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Unique identifier for this provider."""

    @abstractmethod
    def info(self) -> ProviderInfo:
        """Return static identity and capability metadata."""

    @abstractmethod
    def check_availability(self) -> ProviderAvailability:
        """Check whether the provider is configured and reachable."""

    @abstractmethod
    def generate(self, request: GenerationRequest) -> GenerationResult:
        """Execute or simulate a standardized generation request."""

    def capabilities(self) -> list[ProviderCapability]:
        """Return the list of capabilities declared by this provider."""
        return list(self.info().capabilities)

    def supports(self, capability: ProviderCapability) -> bool:
        """Return True if the provider supports the given capability."""
        return capability in self.info().capabilities
