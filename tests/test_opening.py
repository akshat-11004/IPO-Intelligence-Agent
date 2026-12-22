from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from agents.data_agent import FeedResult
from agents.groq_client import GroqClient, GroqError
from agents.opening_agent import Desk, Evidence, calculate, daily_stage
from agents.opening_chat import ask
from data_sources.analysis_models import (
    FinancialYear,
    Reference,
    SubscriptionObservation,
)
from data_sources.filing_inputs import (
    Anchor,
    ComparablePeer,
    anchor_table,
    anchors,
    financial_candidates,
)
from data_sources.models import INDIA, IPO, IPOFields
from data_sources.opening_provider import annual, disclosure, index
from services.opening import Listing, Position, Profile, Rules, estimate

NOW = datetime(2026, 4, 30, 13, tzinfo=INDIA)
SOURCE = Reference(name="Fixture", retrieved_at=NOW, observed_at=NOW)
TARGET = Profile(name="Fixture Alpha", price=100, sector="Energy", profitable=True)


def sample():
    return [
        Listing(
            name=f"Test {i}",
            listed=date(2026, 1, 1) + timedelta(days=i),
            opening=60 + 10 * i,
            price=100,
            retrieved=NOW,
            source="Test",
        )
        for i in range(8)
    ]


def issue():
    return IPO.attributed(
        IPOFields(
            name=TARGET.name,
            board="Mainboard",
            open_date=date(2026, 4, 27),
            close_date=NOW.date(),
            price_band_max_inr=100,
            lot_size_shares=10,
        ),
        SOURCE,
    )


def test_linear_quartiles_and_signed_lots():
    r = estimate(TARGET, sample(), NOW, Rules())
    assert r.prices == [Decimal("77.50"), Decimal("95.00"), Decimal("112.50")]
    p = Position(price=100, shares=10, lots=2)
    assert p.investment == 2000 and [p.pnl(x) for x in r.prices] == [-450, -100, 250]
    assert p.pnl(0) == -2000
    with pytest.raises(ValueError):
        p.pnl(-1)
    with pytest.raises(ValueError):
        Position(price=100, shares=0)


def test_conflicts_cutoff_and_missing_history():
    rows = sample()
    r = rows[0]
    extras = [
        r,
        r.model_copy(update={"name": "Fixture Alpha Limited"}),
        r.model_copy(update={"name": "Future", "listed": NOW.date()}),
        r.model_copy(update={"name": "Old", "listed": date(2024, 4, 29)}),
    ]
    assert len(estimate(TARGET, rows + extras, NOW, Rules()).peers) == 8
    assert not estimate(TARGET, rows + [r.model_copy(update={"opening": Decimal(66)})], NOW, Rules()).prices
    assert not estimate(TARGET, rows[:-1], NOW, Rules()).prices
    assert not estimate(TARGET, rows, NOW, Rules(months=1)).prices


def test_dated_similarity_filters_ignore_late_optional_evidence():
    rows = sample()
    decision = NOW - timedelta(days=145)
    rows[0] = rows[0].model_copy(update={"decision": decision, "published": decision, "sector": "Finance"})
    assert not estimate(TARGET, rows, NOW, Rules()).prices
    rows[0].published = decision + timedelta(minutes=1)
    assert estimate(TARGET, rows, NOW, Rules()).prices


def test_three_year_assessment_peers_demand_and_staleness():
    years = [
        FinancialYear(
            period_end=date(2024 + i, 3, 31),
            basis="Standalone",
            unit="INR crore",
            source=SOURCE,
            revenue=100 + 10 * i,
            pat=10 + i,
            debt=40,
            equity=80,
            eps_inr=5,
            operating_cash_flow=8,
            verified=True,
        )
        for i in range(3)
    ]
    peers = [
        ComparablePeer(company="Beta", source=SOURCE, pe=18, debt_equity=0.5),
        ComparablePeer(company="Gamma", source=SOURCE, pe=22, debt_equity=0.6),
    ]
    obs = [
        SubscriptionObservation(
            day=NOW.date() - timedelta(days=i), status="Ongoing", qib=6 - 4 * i, source=SOURCE
        )
        for i in (1, 0)
    ]
    ev = Evidence(years, peers, observations=obs)
    report = calculate(issue(), sample(), ev, Rules(), NOW)
    assert report.rating == "Strong" and report.pe == report.peer_pe == 20
    assert report.financial.years[-1].net_margin == 10
    assert report.financial.years[-1].roe == 15
    qib = report.demand.categories["qib"]
    assert qib.growth_pct == 200 and daily_stage(issue(), qib) == "Closing day"
    assert report.demand.categories["retail"].value is None
    years[-1].debt = 200
    years[-1].pat = -1
    weak = calculate(issue(), [], ev, Rules(), NOW)
    assert weak.rating == "Weak" and weak.pe is None
    assert any("Debt" in text for text in weak.risks)
    stale = calculate(issue(), [], ev, Rules(), NOW + timedelta(days=600))
    assert stale.demand.categories["qib"].status == "Stale" and stale.rating == "Insufficient information"
    assert stale.peer_pe is None


def test_pdf_proposals_and_allocation_concentration():
    assert financial_candidates([["Year", "2025"], ["Total revenue", "1,200"], ["Profit after tax", "(40)"]])[
        0
    ][-1] == {"revenue": 1200, "pat": -40}
    assert "100" in anchor_table([["Name of investor", "Shares allocated"], ["Institution", "100"]])
    a = Anchor(investor="Test", category="Foreign institution", shares=30, source=SOURCE)
    b = Anchor(investor="Fund", category="Domestic mutual fund", shares=70, source=SOURCE)
    assert anchors([a, b])["Largest allocation"] == "70.0%"
    with pytest.raises(ValueError):
        anchors([a, a])


def test_fallback_and_validated_feed(monkeypatch):
    http = Mock()
    http.get_json.return_value = {
        "generated": NOW,
        "issues": [
            {
                "name": "Fixture",
                "slug": "fixture",
                "open": "2026-04-27",
                "close": "2026-04-30",
                "offer_type": "ipo",
                "board": "mainboard",
                "band": "90-100",
            }
        ],
    }
    alt = index(http)
    agent = Mock()
    agent.catalog.return_value = FeedResult(None, None, "Failure")
    agent.load.side_effect = lambda key, *args: FeedResult(alt if key == "opening:index" else None, NOW)
    monkeypatch.setattr("agents.opening_agent.utc_now", lambda: NOW)
    d = Desk(agent, Rules())
    assert len(d.public) == 1 and d.warnings and not d.history
    assert d.report(d.public[0], Evidence()).price == 100
    http.get_json.return_value = {"slug": "unrelated"}
    with pytest.raises(ValueError):
        disclosure(http, "fixture", issue())
    row = {
        "board": "Mainboard",
        "issue_name": "Example",
        "listing_price_source": "exchange",
        "issue_price_inr": "100",
        "listing_date": "2025-01-02",
        "listing_price_inr": "120",
        "listing_gain_pct": "20",
    }
    monkeypatch.setattr(
        "data_sources.opening_provider.published_rows",
        lambda *args: ([row, row | {"board": "SME"}, row | {"listing_price_inr": "150"}], "test"),
    )
    assert len(annual(http, 2025).rows) == 1


@pytest.mark.parametrize(
    "question,topic",
    [
        ("What is the estimated opening price?", "range"),
        ("How much could I earn from one lot?", "lots"),
        ("How much could I lose?", "lots"),
        ("Why is this opening range estimated?", "why"),
        ("Is institutional demand strong?", "demand"),
        ("Is the company profitable?", "financial"),
        ("Is this IPO expensive compared with competitors?", "valuation"),
        ("What are the main risks?", "risks"),
        ("Compare these two IPOs.", "compare"),
        ("What if I receive two lots?", "lots"),
    ],
)
def test_tool_routing_and_untrusted_numbers(question, topic):
    client = GroqClient("test")
    client.complete = Mock(return_value='{"answer":"₹999 guaranteed"}')
    report = calculate(issue(), sample(), Evidence(), Rules(), NOW)
    answer = ask(question, [report, report], client)
    assert answer.topic == topic and "999" not in answer.text
    if "two lots" in question:
        assert "2,000.00" in answer.text
    client.complete.side_effect = GroqError("Groq timed out.")
    assert "timed out" in ask(question, [report, report], client).warning


def test_manual_streamlit_missing_history_and_scenario(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file("../app.py", default_timeout=30).run()
    assert app.segmented_control[0].options == ["IPO Dashboard", "IPO Details", "AI Assistant"]
    for label, value in [
        ("Company name", "Fixture Alpha"),
        ("Upper price band (₹)", "100"),
        ("Shares per lot", "10"),
    ]:
        next(x for x in app.text_input if x.label == label).set_value(value)
    next(b for b in app.button if b.label == "Save IPO").click().run()
    assert not app.exception
    assert any("Insufficient comparable IPO data." in m.value for m in app.markdown)
    next(b for b in app.button if b.label.startswith("View details")).click().run()
    app.number_input[0].set_value(2)
    app.number_input[1].set_value(80.0).run()
    assert not app.exception and app.metric[0].value == "-₹400.00"
    next(b for b in app.button if b.label.startswith("Ask about")).click().run()
    app.chat_input[0].set_value("What if I receive two lots?").run()
    assert not app.exception and "2,000.00" in app.text[-1].value


def test_public_profiles_only_accept_captured_preclose_values(tmp_path):
    from agents.opening_agent import attach_profiles, record_profile
    from database.repository import PublicCache

    cache = PublicCache(tmp_path / "archive.sqlite3")
    public = issue().model_copy(update={"listing_date": date(2026, 5, 4), "sector": "Power"})
    obs = SubscriptionObservation(day=NOW.date(), status="Ongoing", qib=5, source=SOURCE)
    record_profile(cache, public, [obs], NOW + timedelta(hours=2))
    assert not cache.opening_profiles()
    record_profile(cache, public, [obs], NOW)
    reference = sample()[0].model_copy(update={"name": "Fixture Alpha Ltd", "listed": date(2026, 5, 4)})
    attach_profiles([reference], cache.opening_profiles())
    assert reference.qib == 5 and reference.published <= reference.decision


def test_provider_selection_cannot_supply_filing_values():
    from data_sources.filing_inputs import select_financial_table

    tables = [(1, [["Year", "2025"], ["Total revenue", "100"]])]
    client = GroqClient("fixture")
    client.complete = Mock(return_value='{"index":0,"revenue":12345}')
    picked = select_financial_table(client, tables)
    assert picked["recognized"] == ["revenue"] and "12345" not in str(picked)
    client.complete.return_value = '{"index":20}'
    with pytest.raises(ValueError):
        select_financial_table(client, tables)


def test_new_general_chat_followup_and_failure():
    client = GroqClient("fixture")
    client.complete = Mock(return_value='{"answer":"QIB refers to institutional bidders."}')
    first = ask("What is QIB?", [], client)
    assert "institutional" in first.text
    ask("How is it calculated?", [], client, [("What is QIB?", first.text)])
    assert first.text in str(client.complete.call_args)
    assert "Which IPO" in ask("How much could I lose?", [], client).text
    client.complete.side_effect = GroqError("Groq timed out.")
    assert "timed out" in ask("What is QIB?", [], client).warning


def test_named_issuer_request_uses_python_and_preserves_zero():
    ev = Evidence(
        observations=[SubscriptionObservation(day=NOW.date(), status="Ongoing", qib=0, source=SOURCE)]
    )
    report = calculate(issue(), sample(), ev, Rules(), NOW)
    reply = ask("What is QIB subscription for Fixture Alpha?", [report], GroqClient())
    assert reply.topic == "demand" and "QIB 0" in reply.text and "Early bidding" not in reply.text


def test_dated_private_reference_enriches_existing_pair_once():
    rows = sample()
    published = NOW - timedelta(days=150)
    richer = rows[0].model_copy(update={"published": published, "decision": published, "sector": "Finance"})
    assert len(estimate(TARGET, rows + [richer], NOW, Rules()).peers) == 7


def test_card_explains_missing_fields_and_escapes_provider_text():
    from ui.opening_summary import (
        financial_description,
        identity_header,
        range_description,
    )

    missing = issue().model_copy(
        update={"price_band_max_inr": None, "lot_size_shares": None, "name": "<b>Example</b>"}
    )
    report = calculate(missing, sample(), Evidence(), Rules(), NOW)
    title, explanation = range_description(report, 8)
    assert "pricing" in title and "Lot size" in explanation
    assert "&lt;b&gt;" in identity_header(report)
    assert "verified accounts" in financial_description(report)[0]
    few = calculate(issue(), sample()[:2], Evidence(), Rules(), NOW)
    assert "2 of the 8" in range_description(few, 8)[1]


def test_card_shows_scenario_sign_and_allotted_lots():
    from ui.opening_summary import outcome, range_description, scenarios

    report = calculate(issue(), sample(), Evidence(), Rules(), NOW)
    assert "gains and losses" in range_description(report, 8)[0]
    html = scenarios(report, 2)
    assert "450 loss" in html and "250 gain" in html
    assert outcome(Decimal(0)) == "Break even"


def test_total_gross_range_uses_all_shares_and_reports_missing_data():
    from ui.opening_summary import gross_range

    report = calculate(issue(), sample(), Evidence(), Rules(), NOW)
    one = gross_range(report, 8, 1)
    two = gross_range(report, 8, 2)
    assert "225 loss" in one and "125 gain" in one and "50 loss" in one
    assert "2 allotted lots" in two and "20 shares" in two
    assert "450 loss" in two and "250 gain" in two and "100 loss" in two
    report.ipo.lot_size_shares = None
    assert "Shares per lot are missing" in gross_range(report, 8, 1)
    report = calculate(issue(), sample()[:2], Evidence(), Rules(), NOW)
    unavailable = gross_range(report, 8, 1)
    assert "2 of the 8" in unavailable and "gross-bounds" not in unavailable


@pytest.mark.parametrize(
    "prices, expected, absent",
    [
        ([100, 100, 100], "Break even", "gain"),
        ([80, 85, 90], "200 loss", "gain"),
        ([110, 115, 120], "200 gain", "loss"),
    ],
)
def test_range_labels_same_sign_and_break_even(prices, expected, absent):
    from ui.opening_summary import gross_range

    report = calculate(issue(), sample(), Evidence(), Rules(), NOW)
    report.comparison.prices = list(map(Decimal, prices))
    bounds = gross_range(report, 8, 1).split('class="gross-bounds">')[1].split("</div>")[0]
    assert expected in bounds and absent not in bounds
    if prices[0] == prices[-1]:
        assert bounds.count("Break even") == 1
