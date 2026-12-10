from app.providers.base import (
    GenerationProvider,
    GenerationRequest,
    GenerationResult,
    ProviderAvailability,
    ProviderCapability,
    ProviderExecutionError,
    ProviderInfo,
    UnsupportedCapabilityError,
)


class MockProvider(GenerationProvider):
    """Deterministic mock provider for testing without generating real media."""

    def __init__(
        self,
        *,
        provider_id: str = "mock",
        capabilities: list[ProviderCapability] | None = None,
        should_fail: bool = False,
        failure_message: str = "Simulated mock provider failure.",
    ) -> None:
        self._provider_id = provider_id
        self._capabilities = (
            list(capabilities)
            if capabilities is not None
            else [
                ProviderCapability.TEXT,
                ProviderCapability.IMAGE,
                ProviderCapability.VIDEO,
                ProviderCapability.AUDIO,
                ProviderCapability.MULTIMODAL,
            ]
        )
        self._should_fail = should_fail
        self._failure_message = failure_message

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            provider_id=self._provider_id,
            display_name="Mock Provider",
            capabilities=list(self._capabilities),
            description="Deterministic simulation provider for automated tests.",
        )

    def check_availability(self) -> ProviderAvailability:
        return ProviderAvailability(
            available=True,
            configured=True,
            reason="Deterministic mock provider is available.",
        )

    def generate(self, request: GenerationRequest) -> GenerationResult:
        if not self.supports(request.capability):
            raise UnsupportedCapabilityError(
                f"Provider '{self._provider_id}' does not support capability '{request.capability.value}'."
            )

        if self._should_fail or request.parameters.get("simulate_failure"):
            message = str(
                request.parameters.get("failure_message") or self._failure_message
            )
            raise ProviderExecutionError(message)

        return GenerationResult(
            provider_id=self._provider_id,
            model=request.model,
            capability=request.capability,
            status="simulated",
            output_path=None,
            metadata={
                "shot_id": request.shot_id,
                "simulated": True,
                "note": "MockProvider does not generate real media.",
            },
            simulated=True,
        )
