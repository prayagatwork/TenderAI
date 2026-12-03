import io
from types import SimpleNamespace
import zipfile

import pytest

from app.adapters.base import TenderListing
from app.adapters.cppp import CpppAdapter
from app.models import Tender
from app.services import detail_extraction
from app.services import tender_document_cache
from app.services.portal_challenges import (
    OfficialPortalChallengeError,
    assert_no_portal_challenge,
    classify_portal_challenge,
)


def test_audio_captcha_payload_is_classified_and_blocked():
    html = "<html><body>Audio CAPTCHA verification code required</body></html>"

    challenge = classify_portal_challenge(html)

    assert challenge is not None
    assert challenge.kind == "captcha"
    with pytest.raises(OfficialPortalChallengeError):
        assert_no_portal_challenge(html, "test-captcha")


def test_document_captcha_is_detected_beyond_portal_header():
    html = "<html>" + ("header-navigation " * 1500) + '<form id="frmCaptcha">Please fill the Captcha.</form>'

    challenge = classify_portal_challenge(html)

    assert challenge is not None
    assert challenge.kind == "captcha"


def test_access_denied_payload_is_classified_as_blocked():
    challenge = classify_portal_challenge("<html>Access Denied by AWS WAF</html>")

    assert challenge is not None
    assert challenge.kind == "blocked"


def test_cppp_structural_fallback_parses_table_without_expected_ids():
    html = """
    <html>
      <body>
        <table>
          <tr><th>Tender Title</th><th>Reference No</th><th>Closing Date</th><th>Bid Opening</th></tr>
          <tr>
            <td><a href="/eprocure/app?component=view&page=FrontEndTenderDetails">1. Road repair tender</a></td>
            <td>CPPP/2026/001</td>
            <td>31-Dec-2099 03:00 PM</td>
            <td>01-Jan-2100 11:00 AM</td>
          </tr>
        </table>
      </body>
    </html>
    """

    listings = CpppAdapter().parse_listing(html)

    assert len(listings) == 1
    assert listings[0].title == "Road repair tender"
    assert listings[0].reference_number == "CPPP/2026/001"


def test_cppp_search_result_parser_extracts_reference_and_fresh_detail_url():
    html = """
    <table>
      <tr>
        <th>S.No</th><th>e-Published Date</th><th>Closing Date</th><th>Opening Date</th>
        <th>Title and Ref.No./Tender ID</th><th>Organisation Chain</th>
      </tr>
      <tr>
        <td>1.</td><td>03-Jul-2026 06:00 PM</td><td>22-Jul-2026 04:00 PM</td><td>23-Jul-2026 04:00 PM</td>
        <td>
          <a href="/nicgep/app?component=%24DirectLink_0&amp;page=FrontEndAdvancedSearchResult&amp;service=direct&amp;session=T&amp;sp=fresh">
            [UMCSB/Edu/SS/2026]
          </a>
          [UMC/Edu/04/2026-27][2026_UMC_1314372_1]
        </td>
        <td>Ulhasnagar Municipal Corporation</td>
      </tr>
    </table>
    """

    listings = CpppAdapter("https://mahatenders.gov.in/nicgep/app", "MahaTenders").parse_search_results(html)

    assert len(listings) == 1
    assert listings[0].title == "UMCSB/Edu/SS/2026"
    assert listings[0].reference_number == "UMC/Edu/04/2026-27"
    assert "sp=fresh" in listings[0].detail_url


def test_detail_recovery_uses_public_reference_search_when_tender_left_homepage(monkeypatch):
    fresh_url = "https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=fresh"

    class FakeAdapter:
        opener = object()

        def __init__(self, *_args, **_kwargs):
            pass

        def fetch_listing_pages(self):
            return "<html><form id='tenderSearch'></form></html>"

        def parse_listing(self, _html):
            return []

        def search_tenders(self, search_term, listing_html=None):
            assert search_term == "UMC/Edu/04/2026-27"
            assert listing_html is not None
            return [
                TenderListing(
                    source_portal="MahaTenders",
                    listing_type="search_result",
                    title="UMCSB/Edu/SS/2026",
                    reference_number="UMC/Edu/04/2026-27",
                    closing_date="22-Jul-2026 04:00 PM",
                    bid_opening_date="23-Jul-2026 04:00 PM",
                    detail_url=fresh_url,
                    source_url="https://mahatenders.gov.in/nicgep/app",
                )
            ]

    monkeypatch.setattr(detail_extraction, "CpppAdapter", FakeAdapter)
    monkeypatch.setattr(
        detail_extraction,
        "fetch_html_with_opener",
        lambda url, opener, context: "<html><table><tr><td>Tender ID</td><td>2026_UMC_1314372_1</td></tr></table></html>",
    )
    tender = Tender(
        source_portal="MahaTenders",
        source_url="https://mahatenders.gov.in/nicgep/app",
        detail_url="https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=expired",
        tender_id="stored-id",
        reference_number="UMC/Edu/04/2026-27",
        title="First Extension",
    )

    detail_url, detail_html = detail_extraction.fetch_fresh_nic_detail_html(tender)

    assert detail_url == fresh_url
    assert "2026_UMC_1314372_1" in detail_html


def test_reference_mismatch_does_not_fall_back_to_generic_title():
    tender = Tender(reference_number="REF/ONE", title="First Extension")

    assert detail_extraction.listing_matches_tender("REF/TWO", "First Extension", tender) is False


def test_detail_parser_keeps_only_real_linked_documents_in_matching_order():
    html = """
    <table>
      <tr><td>Supported file type</td><td>.pdf</td><td>.xls</td></tr>
      <tr>
        <td>1</td>
        <td><a id="docDownoad" href="/nicgep/app?service=direct&amp;session=T&amp;sp=notice">Tendernotice_1.pdf</a></td>
        <td>NIT</td>
      </tr>
      <tr>
        <td>1</td><td>Tender Documents</td>
        <td><a id="docDownoad_1" href="/nicgep/app?service=direct&amp;session=T&amp;sp=tender">Tenderdocuments.pdf</a></td>
      </tr>
      <tr>
        <td>2</td><td>BOQ</td>
        <td><a id="docDownoad_2" href="/nicgep/app?service=direct&amp;session=T&amp;sp=boq">BOQ_2252860.xls</a></td>
      </tr>
    </table>
    """

    fields = detail_extraction.parse_detail_fields(html, "https://mahatenders.gov.in/nicgep/app")

    assert fields["document_names"] == "Tendernotice_1.pdf | Tenderdocuments.pdf | BOQ_2252860.xls"
    assert fields["document_links"].split(" | ") == [
        "https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=notice",
        "https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=tender",
        "https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=boq",
    ]


def test_nic_document_download_reuses_detail_cookie_session(monkeypatch):
    html = """
    <table><tr><td><a id="docDownoad" href="https://mahatenders.gov.in/nicgep/app?service=direct&amp;session=T&amp;sp=document">Tender.pdf</a></td></tr></table>
    """
    opener = object()
    session = detail_extraction.NicDetailSession(
        cache_key="maha|ref",
        detail_url="https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=detail",
        html=html,
        opener=opener,
        created_at=0,
    )
    monkeypatch.setattr(detail_extraction, "fetch_fresh_nic_detail_session", lambda tender, force_refresh=False: session)
    observed = {}

    def fake_fetch(url, received_opener, referer=""):
        observed.update(url=url, opener=received_opener, referer=referer)
        return b"official-pdf", "application/pdf"

    monkeypatch.setattr(detail_extraction, "fetch_binary_with_opener", fake_fetch)
    tender = Tender(
        source_portal="MahaTenders",
        source_url="https://mahatenders.gov.in/nicgep/app",
        detail_url=session.detail_url,
        tender_id="2026_TEST_1",
        reference_number="REF/2026/1",
        title="Test tender",
    )

    filename, content, media_type = detail_extraction.fetch_nic_tender_document(tender, 0)

    assert (filename, content, media_type) == ("Tender.pdf", b"official-pdf", "application/pdf")
    assert observed == {
        "url": "https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=document",
        "opener": opener,
        "referer": session.detail_url,
    }


def test_nic_packet_zip_is_downloaded_once_and_files_are_extracted(monkeypatch):
    html = """
    <a id="DirectLink_8" href="https://mahatenders.gov.in/nicgep/app?service=direct&amp;session=T&amp;sp=packet">Download as zip file</a>
    <table>
      <tr><td>1</td><td>Tender Documents</td><td>Tenderdocuments.pdf</td></tr>
      <tr><td>2</td><td>BOQ</td><td>BOQ_2252860.xls</td></tr>
    </table>
    """
    packet_buffer = io.BytesIO()
    with zipfile.ZipFile(packet_buffer, "w") as archive:
        archive.writestr("Tenderdocuments.pdf", b"%PDF-tender")
        archive.writestr("nested/BOQ_2252860.xls", b"excel-content")
    packet = packet_buffer.getvalue()
    session = detail_extraction.NicDetailSession(
        cache_key="maha|packet",
        detail_url="https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=detail",
        html=html,
        opener=object(),
        created_at=0,
    )
    monkeypatch.setattr(detail_extraction, "fetch_fresh_nic_detail_session", lambda tender, force_refresh=False: session)
    calls = []

    def fake_fetch(url, opener, referer=""):
        calls.append(url)
        return packet, "application/zip"

    monkeypatch.setattr(detail_extraction, "fetch_binary_with_opener", fake_fetch)
    tender = Tender(
        source_portal="MahaTenders",
        source_url="https://mahatenders.gov.in/nicgep/app",
        detail_url=session.detail_url,
        tender_id="2026_TEST_PACKET",
        reference_number="REF/2026/PACKET",
        title="Packet tender",
    )

    first = detail_extraction.fetch_nic_tender_document(tender, 0)
    second = detail_extraction.fetch_nic_tender_document(tender, 1)

    assert first == ("Tenderdocuments.pdf", b"%PDF-tender", "application/octet-stream")
    assert second == ("BOQ_2252860.xls", b"excel-content", "application/octet-stream")
    assert calls == ["https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=packet"]


def test_server_document_cache_survives_without_portal_session(tmp_path, monkeypatch):
    settings = SimpleNamespace(resolved_upload_dir=tmp_path, max_document_download_mb=5)
    monkeypatch.setattr(tender_document_cache, "get_settings", lambda: settings)
    tender = Tender(
        id=321,
        source_portal="MahaTenders",
        source_url="https://mahatenders.gov.in/nicgep/app",
        detail_url="https://mahatenders.gov.in/nicgep/app",
        tender_id="2026_TEST_2",
        reference_number="REF/2026/2",
        title="Cached tender",
        document_names="Tendernotice_1.pdf",
        document_links="https://mahatenders.gov.in/nicgep/app?service=direct&session=T&sp=expired",
    )
    tender_document_cache.write_cached_tender_document(tender, "Tendernotice_1.pdf", b"cached-pdf")
    monkeypatch.setattr(
        tender_document_cache,
        "fetch_nic_tender_document",
        lambda *_args, **_kwargs: pytest.fail("portal should not be called when durable cache exists"),
    )

    filename, content, media_type = tender_document_cache.cache_single_tender_document(tender, 0, None)

    assert (filename, content, media_type) == ("Tendernotice_1.pdf", b"cached-pdf", "application/pdf")


def test_human_import_accepts_official_packet_zip_and_persists_expected_files(tmp_path, monkeypatch):
    settings = SimpleNamespace(resolved_upload_dir=tmp_path, max_document_download_mb=5)
    monkeypatch.setattr(tender_document_cache, "get_settings", lambda: settings)
    tender = Tender(
        id=654,
        source_portal="MahaTenders",
        source_url="https://mahatenders.gov.in/nicgep/app",
        detail_url="https://mahatenders.gov.in/nicgep/app",
        tender_id="2026_TEST_IMPORT",
        reference_number="REF/2026/IMPORT",
        title="Import tender",
        document_names="Tendernotice_1.pdf | Tenderdocuments.pdf | BOQ_2252860.xls",
        document_links="notice | packet | packet",
    )
    packet_buffer = io.BytesIO()
    with zipfile.ZipFile(packet_buffer, "w") as archive:
        archive.writestr("Tenderdocuments.pdf", b"%PDF-official")
        archive.writestr("folder/BOQ_2252860.xls", b"official-excel")

    class FakeDb:
        def add(self, _record):
            pass

        def delete(self, _record):
            pass

    result = tender_document_cache.import_tender_document_payloads(
        tender,
        [("packet.zip", packet_buffer.getvalue(), "application/zip")],
        FakeDb(),
    )

    assert result.cached_document_names == ("Tenderdocuments.pdf", "BOQ_2252860.xls")
    assert result.items[0].status == "cached"
    assert tender_document_cache.read_cached_tender_document(tender, "Tenderdocuments.pdf")[0] == b"%PDF-official"
    assert tender_document_cache.read_cached_tender_document(tender, "BOQ_2252860.xls")[0] == b"official-excel"
