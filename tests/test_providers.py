import os
from pathlib import Path

TEST_DB = Path(__file__).parent / "test_production.sqlite3"
os.environ.setdefault("ITV_DB_PATH", str(TEST_DB))

import httpx
import pytest
from fastapi.testclient import TestClient
from app.core.config import get_provider_timeout_seconds
from app.init_db import seed
from app.main import app
from app.providers import (
    ComfyUIProvider,
    DuplicateProviderError,
    GenerationRequest,
    MockProvider,
    OllamaProvider,
    ProviderCapability,
    ProviderError,
    ProviderExecutionError,
    ProviderNotFoundError,
    ProviderRegistry,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.providers.http_probe import probe_http_endpoint


def setup_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()
    seed()


def teardown_module() -> None:
    if TEST_DB.exists():
        TEST_DB.unlink()


def test_provider_registration_and_lookup() -> None:
    registry = ProviderRegistry()
    mock = MockProvider()
    comfy = ComfyUIProvider()

    registry.register(mock)
    registry.register(comfy)

    assert registry.get("mock") is mock
    assert registry.get("comfyui") is comfy
    assert [p.provider_id for p in registry.list_providers()] == ["mock", "comfyui"]


def test_duplicate_provider_registration_rejected() -> None:
    registry = ProviderRegistry()
    registry.register(MockProvider())

    with pytest.raises(DuplicateProviderError) as exc_info:
        registry.register(MockProvider())
    assert isinstance(exc_info.value, ProviderError)


def test_unknown_provider_lookup_raises_error() -> None:
    registry = ProviderRegistry()
    with pytest.raises(ProviderNotFoundError) as exc_info:
        registry.get("nonexistent-provider")
    assert isinstance(exc_info.value, ProviderError)


def test_capability_reporting_and_unsupported_capability_error() -> None:
    comfy = ComfyUIProvider()
    ollama = OllamaProvider()
    text_only_mock = MockProvider(
        provider_id="mock-text",
        capabilities=[ProviderCapability.TEXT],
    )

    assert comfy.capabilities() == [ProviderCapability.IMAGE, ProviderCapability.VIDEO]
    assert comfy.supports(ProviderCapability.IMAGE) is True
    assert comfy.supports(ProviderCapability.AUDIO) is False

    assert ollama.capabilities() == [
        ProviderCapability.TEXT,
        ProviderCapability.MULTIMODAL,
    ]
    assert ollama.supports(ProviderCapability.TEXT) is True
    assert ollama.supports(ProviderCapability.VIDEO) is False

    with pytest.raises(UnsupportedCapabilityError) as exc_info:
        text_only_mock.generate(
            GenerationRequest(
                shot_id="EP01-S001",
                model="mock-v1",
                prompt="Generate audio",
                capability=ProviderCapability.AUDIO,
            )
        )
    assert isinstance(exc_info.value, ProviderError)


def test_mock_provider_generation_success() -> None:
    mock = MockProvider()
    result = mock.generate(
        GenerationRequest(
            shot_id="EP01-S001",
            model="mock-sdxl",
            prompt="Mumbai skyline at monsoon dusk",
            capability=ProviderCapability.IMAGE,
            parameters={"steps": 20},
        )
    )

    assert result.provider_id == "mock"
    assert result.model == "mock-sdxl"
    assert result.capability == ProviderCapability.IMAGE
    assert result.status == "simulated"
    assert result.output_path is None
    assert result.simulated is True
    assert result.metadata["simulated"] is True


def test_mock_provider_failure_simulation() -> None:
    failing_mock = MockProvider(should_fail=True, failure_message="Forced failure")
    request = GenerationRequest(
        shot_id="EP01-S001",
        model="mock-v1",
        prompt="Test prompt",
        capability=ProviderCapability.TEXT,
    )
    with pytest.raises(ProviderExecutionError, match="Forced failure"):
        failing_mock.generate(request)

    param_mock = MockProvider()
    with pytest.raises(ProviderExecutionError, match="Timeout simulated"):
        param_mock.generate(
            GenerationRequest(
                shot_id="EP01-S001",
                model="mock-v1",
                prompt="Test prompt",
                capability=ProviderCapability.TEXT,
                parameters={
                    "simulate_failure": True,
                    "failure_message": "Timeout simulated",
                },
            )
        )


def test_unconfigured_comfyui_availability_and_generate_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("YUCI_COMFYUI_ENDPOINT", raising=False)
    comfy = ComfyUIProvider()
    availability = comfy.check_availability()

    assert availability.configured is False
    assert availability.available is False
    assert "not configured" in (availability.reason or "").lower()

    with pytest.raises(ProviderUnavailableError):
        comfy.generate(
            GenerationRequest(
                shot_id="EP01-S001",
                model="sdxl-base-1.0",
                prompt="Test image",
                capability=ProviderCapability.IMAGE,
            )
        )


def test_unconfigured_ollama_availability_and_generate_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("YUCI_OLLAMA_ENDPOINT", raising=False)
    ollama = OllamaProvider()
    availability = ollama.check_availability()

    assert availability.configured is False
    assert availability.available is False
    assert "not configured" in (availability.reason or "").lower()

    with pytest.raises(ProviderUnavailableError):
        ollama.generate(
            GenerationRequest(
                shot_id="EP01-S001",
                model="llama3.1",
                prompt="Test text",
                capability=ProviderCapability.TEXT,
            )
        )


def test_provider_discovery_api_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YUCI_COMFYUI_ENDPOINT", raising=False)
    monkeypatch.delenv("YUCI_OLLAMA_ENDPOINT", raising=False)

    with TestClient(app) as client:
        listing = client.get("/api/v1/providers")
        assert listing.status_code == 200
        providers = listing.json()
        by_id = {p["provider_id"]: p for p in providers}

        assert {"mock", "comfyui", "ollama"}.issubset(by_id.keys())
        assert by_id["mock"]["available"] is True
        assert by_id["mock"]["configured"] is True
        assert by_id["comfyui"]["available"] is False
        assert by_id["comfyui"]["configured"] is False
        assert by_id["ollama"]["available"] is False
        assert by_id["ollama"]["configured"] is False

        # Ensure no endpoint URLs or secret fields are exposed
        for p in providers:
            assert set(p.keys()) == {
                "provider_id",
                "display_name",
                "description",
                "capabilities",
                "available",
                "configured",
                "availability_reason",
            }

        single = client.get("/api/v1/providers/comfyui")
        assert single.status_code == 200
        assert single.json()["capabilities"] == ["image", "video"]

        missing = client.get("/api/v1/providers/does-not-exist")
        assert missing.status_code == 404


def test_mock_provider_empty_capabilities_supports_none() -> None:
    empty_mock = MockProvider(provider_id="mock-empty", capabilities=[])
    assert empty_mock.capabilities() == []

    for cap in ProviderCapability:
        assert empty_mock.supports(cap) is False
        with pytest.raises(UnsupportedCapabilityError):
            empty_mock.generate(
                GenerationRequest(
                    shot_id="EP01-S001",
                    model="mock-v1",
                    prompt="Should be rejected",
                    capability=cap,
                )
            )


@pytest.mark.parametrize(
    ("status_code", "expected_available", "expected_fragment"),
    [
        (200, True, "reachable"),
        (404, False, "404"),
        (401, False, "401"),
        (500, False, "500"),
    ],
)
def test_http_probe_status_codes(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_available: bool,
    expected_fragment: str,
) -> None:
    def fake_get(url: str, timeout: float) -> httpx.Response:
        return httpx.Response(status_code=status_code, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    available, reason = probe_http_endpoint("http://localhost:8188", "/system_stats")

    assert available is expected_available
    assert expected_fragment in (reason or "").lower()


@pytest.mark.parametrize(
    ("exc_factory", "expected_name"),
    [
        (lambda req: httpx.ReadTimeout("timed out", request=req), "ReadTimeout"),
        (lambda req: httpx.ConnectError("connection refused", request=req), "ConnectError"),
    ],
)
def test_http_probe_network_errors(
    monkeypatch: pytest.MonkeyPatch,
    exc_factory,
    expected_name: str,
) -> None:
    def fake_get(url: str, timeout: float) -> httpx.Response:
        raise exc_factory(httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    available, reason = probe_http_endpoint("http://localhost:11434", "/api/tags")

    assert available is False
    assert expected_name in (reason or "")


def test_provider_timeout_seconds_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YUCI_PROVIDER_TIMEOUT_SECONDS", raising=False)
    assert get_provider_timeout_seconds() == 2.0

    monkeypatch.setenv("YUCI_PROVIDER_TIMEOUT_SECONDS", "5.5")
    assert get_provider_timeout_seconds() == 5.5

    for invalid_value in ("abc", "nan", "inf", "0", "-1.5"):
        monkeypatch.setenv("YUCI_PROVIDER_TIMEOUT_SECONDS", invalid_value)
        with pytest.raises(ValueError, match="YUCI_PROVIDER_TIMEOUT_SECONDS"):
            get_provider_timeout_seconds()
