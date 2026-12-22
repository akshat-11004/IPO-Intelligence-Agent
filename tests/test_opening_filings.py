"""Deterministic fixtures only. No real network or external provider credentials."""

from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest

from agents.data_agent import DataAgent, FeedResult
from agents.opening_agent import Desk, Evidence, PublicProfile, record_profile
from agents.opening_chat import Question, opening
from agents.opening_filings import load_filing, reviewed_sme
from data_sources import sebi
from data_sources.analysis_models import Reference
from data_sources.base_provider import ProviderError
from data_sources.ipo_provider import CatalogFeed
from data_sources.models import INDIA, IPO, IPOFields
from data_sources.opening_provider import Index, index
from data_sources.rhp_statements import (
    Filing,
    annual_columns,
    borrowings,
    cover_board,
    listed_peers,
    normal_rows,
    number,
    parse_filing,
    reconciled,
    statements,
)
from database.repository import PublicCache
from services.opening import Rules

NOW = datetime(2026, 12, 22, 13, tzinfo=INDIA)
URL = sebi.ORIGIN + "/sebi_data/attachdocs/dec-2026/1234.PDF"
LINK = sebi.ORIGIN + "/filings/public-issues/dec-2026/fixture-alpha-limited-rhp_123.html"
SOURCE = Reference(name="Test RHP", url=URL, retrieved_at=NOW, page=1)
COVER = """RED HERRING PROSPECTUS
FIXTURE ALPHA LIMITED
Corporate Identity Number
Proposed to be listed on National Stock Exchange of India Limited and BSE Limited
December 21, 2026 and December 23, 2026"""


def issue(board="Mainboard", name="Fixture Alpha", price=100):
    return IPO.attributed(
        IPOFields(
            name=name,
            board=board,
            open_date="2026-12-21",
            close_date="2026-12-23",
            listing_date="2026-12-28",
            price_band_max_inr=price,
        ),
        SOURCE,
    )


def page(title, rows):
    p = Mock()
    p.get_text.return_value = title
    table = Mock()
    table.extract.return_value = rows
    p.find_tables.return_value.tables = [table]
    return p


def income():
    return [
        ["Particulars", "Six months", "For the", "For the", "For the"],
        [None, "ended September", "year ended", "year ended", "year ended"],
        [None, "30, 2026", "March 31, 2026", "March 31, 2025", "March 31, 2024"],
        ["Revenue from operations", "990", "120", "110", "100"],
        ["Other income", "5", "5", "5", "5"],
        ["Total income", "995", "125", "115", "105"],
        ["Profit before tax", "55", "30", "25", "(4)"],
        ["Total tax expenses", "5", "5", "5", "(1)"],
        ["Profit after tax", "50", "25", "20", "(3)"],
        ["Diluted (in INR)", "2", "1.25", "1", "(0.15)"],
    ]


def filing():
    document = [page(COVER, []), page("RESTATED STATEMENT OF PROFIT AND LOSS (INR million)", income())]
    result = Filing(source=SOURCE, board=cover_board(COVER, issue()))
    statements(document, result)
    return result


def test_verify_issuer_window_board_and_malformed_pdf():
    assert cover_board(COVER, issue()) == "Mainboard"
    assert (
        cover_board(COVER.replace("National Stock Exchange of India", "Emerge Platform of NSE"), issue())
        == "SME"
    )
    for invalid in [COVER.replace("21,", "20,"), "Draft " + COVER, COVER.replace("FIXTURE", "NEW FIXTURE")]:
        with pytest.raises(ProviderError):
            cover_board(invalid, issue())
    with pytest.raises(ProviderError):
        parse_filing(b"%PDF-unreadable", URL, issue())


def test_financial_periods_signs_units_and_reconciliation():
    result = filing()
    assert [y.period_end.year for y in result.years] == [2024, 2025, 2026]
    assert result.years[0].pat == -3 and result.years[-1].in_crore("revenue") == 12
    assert result.years[-1].source.page == 2 and result.years[-1].debt is None
    assert number("1,23,456.78") == 123456.78 and number("-") is None and number("1,23") is None
    rows = income()
    rows[5][2] = "126"
    rows[7][3] = None
    assert reconciled(rows, 2) is None and reconciled(rows, 3) is None
    rows[2][3] = rows[2][2]
    assert not annual_columns(rows)


def test_serial_columns_and_both_borrowing_components_required():
    rows = normal_rows(
        [
            ["Particulars", None, "As at March 31, 2026"],
            ["2", "Non-current liabilities", ""],
            [None, "(i) Borrowings", "4"],
            ["3", "Current liabilities", ""],
            [None, "(i) Borrowings", "6"],
        ]
    )
    assert annual_columns(rows, True) == {date(2026, 3, 31): 1}
    assert borrowings(rows, 1) == 10 and borrowings(rows[:-1], 1) is None
    assert borrowings(rows + [rows[-1]], 1) is None


def test_valuations_require_a_dated_listed_peer_and_positive_multiple():
    f = filing()
    table = [
        ["Name of Company", "P/E"],
        ["Listed peers", ""],
        ["Beta Limited", "14.5"],
        ["Gamma Limited", "NA"],
        ["Fixture Alpha Limited", "40"],
        ["Delta Limited", "-2"],
    ]
    p = page("Listed peers, diluted P/E", table)
    doc = [page("", [])] * 65 + [p]
    listed_peers(doc, f, issue())
    assert not f.peers
    p.get_text.return_value += " Closing market price of equity shares on NSE on December 8, 2026"
    listed_peers(doc, f, issue())
    assert [(p.company, p.pe, p.source.page) for p in f.peers] == [("Beta Limited", 14.5, 66)]
    assert f.peers[0].source.observed_at.date() == date(2026, 12, 8)


def test_directory_allowlist_and_ambiguity(monkeypatch):
    directory = sebi.Directory(links=[LINK])
    assert directory.lookup("Fixture Alpha Ltd.") == LINK
    assert not directory.lookup("Alpha")
    directory.links.append(LINK.replace("123", "456"))
    assert not directory.lookup("Fixture Alpha")
    for u in [URL + "?q=yes", URL.replace(".in/", ".in.evil/"), URL.replace("https:", "http:"), URL + "/../"]:
        with pytest.raises(ProviderError):
            sebi.read(None, u)
    monkeypatch.setattr(sebi, "read", lambda *_: b"<iframe src='?file=https://elsewhere.test/doc.pdf'>")
    with pytest.raises(ProviderError):
        sebi.resolve(None, LINK)


def test_public_filing_cache_no_raw_document(tmp_path, monkeypatch):
    agent = DataAgent(PublicCache(tmp_path / "test.db"))
    raw = Mock(
        side_effect=[
            f'<a href="{LINK}">'.encode(),
            f'<iframe src="?file={URL}">'.encode(),
            b"PDF test content",
        ]
    )
    monkeypatch.setattr(sebi, "read", raw)
    monkeypatch.setattr("agents.opening_filings.parse_filing", lambda *args: filing())
    for _ in range(2):
        assert len(load_filing(agent, None, issue(), {}, False).data.years) == 3
    assert raw.call_count == 3
    assert "PDF test content" not in agent.cache.get(sebi.filing_key(issue())).payload


def desk(monkeypatch, primary, alternative, stored=None, filings=False):
    agent = Mock()
    agent.catalog.return_value = FeedResult(CatalogFeed(records=primary, skipped=0), NOW)
    agent.load.side_effect = lambda key, *a, **k: FeedResult(
        alternative if key == "opening:index" else None, NOW
    )
    agent.saved_at.return_value = FeedResult(stored, NOW)
    monkeypatch.setattr("agents.opening_agent.utc_now", lambda: NOW)
    return Desk(agent, Rules(), filings=filings)


def test_board_cross_checks_in_both_directions(monkeypatch):
    alt = Index(records={"test": issue(name="Fixture Alpha Limited")})
    assert not desk(monkeypatch, [issue("SME")], alt).public
    http = Mock()
    http.get_json.return_value = {
        "issues": [
            {
                "name": "Fixture Alpha Ltd",
                "board": "sme",
                "open": "2026-12-21",
                "close": "2026-12-23",
                "offer_type": "ipo",
                "slug": "test",
            }
        ]
    }
    assert not desk(monkeypatch, [issue()], index(http)).public
    assert reviewed_sme(issue(name="Eco Fuel Systems (India) Limited"))
    assert not desk(monkeypatch, [issue()], alt, Filing(source=SOURCE, board="SME")).public


def test_ambiguous_price_withheld_and_offline_report(monkeypatch):
    d = desk(monkeypatch, [issue()], Index(records={"test": issue(price=120)}), filings=True)
    report = d.report(d.public[0], Evidence())
    assert report.price is None and any("disagree" in w for w in report.warnings)
    assert not report.financial.years


def test_cached_financials_in_chat_and_private_input_isolation(monkeypatch):
    d = desk(monkeypatch, [issue()], Index(records={}), filing())
    ev = Evidence()
    report = d.report(d.public[0], ev)
    assert not ev.years and report.pe == 80
    reply = opening(Question(topic="financial"), report)
    assert "Revenue" in reply.text and "page 2" in reply.text
    d.filings = True
    external = Mock(side_effect=AssertionError("No private requests"))
    monkeypatch.setattr("agents.opening_agent.load_filing", external)
    assert not d.report(issue(name="Private company"), ev).financial.years
    external.assert_not_called()


def test_historical_profile_respects_retrieval_and_close_cutoff():
    cache = Mock()
    cache.get.return_value = None
    record_profile(cache, issue(), [], NOW - timedelta(minutes=1), filing())
    record_profile(cache, issue(), [], NOW + timedelta(days=1, hours=2), filing())
    cache.save.assert_not_called()
    record_profile(cache, issue(), [], NOW, filing())
    profile = PublicProfile.model_validate_json(cache.save.call_args.args[1])
    assert profile.pe == 80 and profile.profitable and profile.published <= profile.decision


def test_only_actual_section_headings_and_unique_id():
    from data_sources.rhp_statements import company_sections

    f = filing()
    doc = [page("U12345AB2010PLC123456", [])] + [page("", [])] * 9
    doc.extend(
        [
            page("OUR BUSINESS ....... 56", []),
            page("43 SECTION II: RISK FACTORS", []),
            page("OUR BUSINESS Activities", []),
            page("OUR MANAGEMENT", []),
        ]
    )
    company_sections(doc, f)
    assert f.company_id == "U12345AB2010PLC123456"
    assert f.sections == {"Business": 13, "Risk factors": 12, "Management": 14}


def test_sebi_rejects_redirects_large_files_and_unexpected_content(monkeypatch):
    from unittest.mock import MagicMock

    http = Mock(robots={sebi.ORIGIN: (None, None, [], 0, 0)}, paused_until={})
    response = MagicMock()
    request = MagicMock()
    request.return_value.__enter__.return_value = response
    monkeypatch.setattr(sebi.requests, "get", request)
    for status, headers in [
        (302, {}),
        (200, {"Content-Length": str(36 * 1024**2)}),
        (200, {}),
        (429, {"Retry-After": "300"}),
    ]:
        response.status_code = status
        response.headers = headers
        response.iter_content.return_value = [b"html"]
        with pytest.raises(ProviderError):
            sebi.read(http, URL)
    assert not request.call_args.kwargs["allow_redirects"]
    assert sebi.ORIGIN in http.paused_until


def test_failed_refresh_preserves_original_filing_timestamp(tmp_path, monkeypatch):
    from data_sources.models import utc_now

    agent = DataAgent(PublicCache(tmp_path / "test.db"))
    original = filing()
    agent.cache.save(sebi.filing_key(issue()), original.model_dump_json(), utc_now() - timedelta(days=8))
    monkeypatch.setattr(sebi, "read", Mock(side_effect=ProviderError("Timed out")))
    result = load_filing(agent, None, issue(), {"rhp": URL}, True)
    assert result.message == "Timed out"
    assert result.data == original and result.data.source.retrieved_at == NOW
