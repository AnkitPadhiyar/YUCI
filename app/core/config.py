from pathlib import Path
import math
import os
ROOT_DIR = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT_DIR / "state"
DB_PATH = Path(os.getenv("ITV_DB_PATH", str(STATE_DIR / "production.sqlite3")))
PROJECT_FILE = ROOT_DIR / "config" / "project.json"
SEASON_FILE = ROOT_DIR / "manifests" / "season_01.json"
EPISODE_MANIFEST_DIR = ROOT_DIR / "manifests"


def get_comfyui_endpoint() -> str | None:
    """Return configured ComfyUI base URL from environment, if set."""
    value = os.getenv("YUCI_COMFYUI_ENDPOINT", "").strip()
    return value or None


def get_ollama_endpoint() -> str | None:
    """Return configured Ollama base URL from environment, if set."""
    value = os.getenv("YUCI_OLLAMA_ENDPOINT", "").strip()
    return value or None


def get_provider_timeout_seconds() -> float:
    """Return validated positive HTTP probe timeout in seconds."""
    raw = os.getenv("YUCI_PROVIDER_TIMEOUT_SECONDS", "2.0").strip()
    try:
        timeout = float(raw)
    except ValueError as exc:
        raise ValueError(
            f"Invalid YUCI_PROVIDER_TIMEOUT_SECONDS value {raw!r}: must be a positive number."
        ) from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError(
            f"Invalid YUCI_PROVIDER_TIMEOUT_SECONDS value {raw!r}: must be greater than 0."
        )
    return timeout
