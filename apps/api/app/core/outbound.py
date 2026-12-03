from __future__ import annotations

from http.client import HTTPResponse
from urllib.parse import urlparse

from app.core.config import get_settings


class OutboundFetchError(ValueError):
    pass


def validate_official_source_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise OutboundFetchError("Only http and https source URLs are supported")
    if not parsed.hostname:
        raise OutboundFetchError("Source URL must include a host")

    host = parsed.hostname.lower()
    allowed_hosts = get_settings().allowed_source_host_list
    if not any(host == allowed or host.endswith(f".{allowed}") for allowed in allowed_hosts):
        raise OutboundFetchError(f"Source host is not allowlisted: {host}")
    return url


def read_limited(response: HTTPResponse, max_bytes: int) -> bytes:
    content = response.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise OutboundFetchError("Source response exceeded the configured download limit")
    return content
