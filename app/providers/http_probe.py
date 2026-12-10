import httpx


def probe_http_endpoint(
    base_url: str, path: str, timeout_seconds: float = 2.0
) -> tuple[bool, str | None]:
    """Probe a local or remote HTTP endpoint without raising on network errors."""
    target = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    try:
        response = httpx.get(target, timeout=timeout_seconds)
        if 200 <= response.status_code < 300:
            return True, "Endpoint is reachable."
        return False, f"Endpoint returned HTTP {response.status_code}."
    except httpx.HTTPError as exc:
        return False, f"Endpoint unreachable: {exc.__class__.__name__}."
