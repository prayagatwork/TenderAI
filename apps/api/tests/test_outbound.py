import pytest

from app.core.config import Settings
from app.core.outbound import OutboundFetchError, read_limited, validate_official_source_url


class DummyResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def read(self, size: int) -> bytes:
        return self.content[:size]


def test_validate_official_source_url_rejects_private_or_untrusted_hosts():
    with pytest.raises(OutboundFetchError):
        validate_official_source_url("http://127.0.0.1/admin")

    with pytest.raises(OutboundFetchError):
        validate_official_source_url("javascript:alert(1)")


def test_validate_official_source_url_accepts_allowlisted_subdomain():
    assert validate_official_source_url("https://eprocure.gov.in/eprocure/app")
    assert validate_official_source_url("https://www.eprocure.gov.in/eprocure/app")


def test_read_limited_rejects_oversized_responses():
    with pytest.raises(OutboundFetchError):
        read_limited(DummyResponse(b"abcdef"), 3)  # type: ignore[arg-type]


def test_api_docs_default_off_in_production(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)

    assert Settings(environment="production").api_docs_enabled is False
