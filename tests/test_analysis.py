from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from agents.data_agent import DataAgent, FeedResult
from agents.ipo_analysis import IPOAnalysisReport, IPOAnalysisService, ipo_identity
from config.strategy import StrategyConfig, default_strategy
from data_sources.analysis_models import (
    AnalysisInputs, CapitalInputs, Disclosures, FinancialYear, GMPObservation, MarketClose, Peer,
    Reference, SubscriptionObservation, knowledge_time,
)
from data_sources.analysis_provider import parse_evidence_csv
from data_sources.models import INDIA, IPO, IPOFields, utc_now
from data_sources.rhp_provider import extract_pdf, proposed_values
from database.analysis_archive import ResearchArchive
from database.repository import PublicCache
from services.demand import analyse_gmp, analyse_subscription, issue_price
from services.exit_strategy import ExitInputs, calculate_exit
from services.fundamentals import analyse_financials, analyse_valuation, cagr, ratio
from services.market import analyse_market
from services.scoring import gmp_fraction
from ui.analysis_demo import demo_inputs, demo_listing_sample
from ui.demo import demo_records


AS_OF = datetime(2026, 12, 10, 14, tzinfo=timezone.utc)


@pytest.fixture
def config():
    return default_strategy()


def source(when=AS_OF, *, received=AS_OF, name="Fictional evidence"):
    return Reference(name=name, observed_at=when, retrieved_at=received, url="https://example.org/fixture")


def issue(**values):
    fields = IPOFields.model_validate({"name": "Fictional Alpha", "board": "Mainboard", **values})
    return IPO.attributed(fields, source(), "fictional-alpha")


def test_gmp_tiers_price_basis_and_dated_average(config):
    ipo = issue(price_band_max_inr=100, lot_size_shares=100)
    points = [GMPObservation(value_inr=5 + 2 * index, source=source(AS_OF - timedelta(days=4 - index)))
              for index in range(5)]
    result = analyse_gmp(points, issue_price(ipo), AS_OF, config)
    assert result.price_basis.label == "Upper price band assumption"
    assert result.percent == 13
    assert result.implied_price == 113
    assert result.averages_inr == {3: 11, 5: 9, 7: 9}
    assert (result.minimum_inr, result.maximum_inr) == (5, 13)
    assert result.volatility_inr == pytest.approx(3.16227766)
    assert result.change_pp == 8
    assert result.slope_pp_day == pytest.approx(2)
    assert result.trend == "Strongly increasing"
    assert result.gap_to_target == 3
    priced = issue(issue_price_inr=104, price_band_max_inr=100)
    assert issue_price(priced).price == 104


@pytest.mark.parametrize(("value", "points"), [
    (-0.01, 0), (0, .15), (4.99, .15), (5, .3), (10, .5), (15, .75), (20, .75), (20.01, 1),
])
def test_gmp_score_boundaries(config, value, points):
    assert gmp_fraction(value, config.gmp_percent_thresholds) == points


def test_stale_future_and_undated_gmp_do_not_earn_points(config):
    ipo = issue(issue_price_inr=100, lot_size_shares=25)
    evidence = AnalysisInputs(gmp=[
        GMPObservation(value_inr=20, source=source(AS_OF - timedelta(days=3))),
        GMPObservation(value_inr=30, source=source(AS_OF + timedelta(minutes=15))),
        GMPObservation(value_inr=99, source=source(AS_OF, received=AS_OF + timedelta(seconds=1))),
    ])
    report = IPOAnalysisService([ipo]).analyse_ipo(ipo_identity(ipo), config, AS_OF, evidence=evidence)
    assert report.gmp.percent == 20
    assert report.gmp.status == "Stale"
    assert report.suitability.factors[0].awarded is None
    assert report.suitability.coverage_pct == 0
    assert report.suitability.normalised_score is None
    assert (report.suitability.lower_bound, report.suitability.upper_bound) == (0, 100)
    assert any("GMP freshness" in flag.name for flag in report.risk.flags)
    undated = GMPObservation(value_inr=20, source=source(None))
    assert analyse_gmp([undated], issue_price(ipo), AS_OF, config).status == "Time unavailable"


def subscription(day_offset=0, status="Ongoing", provider="Fixture desk", **fields):
    stamp = AS_OF - timedelta(days=day_offset)
    return SubscriptionObservation(day=stamp.astimezone(INDIA).date(), status=status,
                                   source=source(stamp, name=provider), **fields)


def test_subscription_early_low_is_provisional_and_final_low_scores_zero(config):
    ipo = issue(open_date=date(2026, 12, 8), close_date=date(2026, 12, 10), issue_price_inr=100)
    service = IPOAnalysisService([ipo])
    partial = service.analyse_ipo(
        ipo_identity(ipo), config, AS_OF, evidence=AnalysisInputs(subscription=[subscription(qib=0, nii=2, retail=10)]),
    )
    factors = {factor.key: factor for factor in partial.suitability.factors}
    assert factors["qib"].status == "Provisional"
    assert factors["qib"].awarded is None
    assert factors["nii"].awarded == 4.5
    assert factors["retail"].awarded == 3.75
    final = service.analyse_ipo(
        ipo_identity(ipo), config, AS_OF, evidence=AnalysisInputs(subscription=[subscription(status="Final", qib=.5)]),
    )
    assert final.suitability.factors[2].awarded == 0
    assert final.risk.classification == "High"
    assert any(flag.name == "Weak final institutional demand" for flag in final.risk.flags)


def test_subscription_growth_acceleration_and_provider_conflict(config):
    rows = [subscription(2, qib=1, overall=1), subscription(1, qib=3, overall=3),
            subscription(status="Final", qib=8, overall=8),
            subscription(status="Final", qib=9, overall=8, provider="Another fixture desk")]
    result = analyse_subscription(rows, AS_OF, config)
    assert result.categories["overall"].growth_pct == 700
    assert result.categories["overall"].acceleration == 3
    assert result.categories["qib"].status == "Conflicting"
    assert result.categories["overall"].status == "Available"
    assert len(result.conflicts) == 1


def annual(year, **overrides):
    values = {
        "period_end": date(year, 3, 31), "basis": "Consolidated", "unit": "INR crore",
        "revenue": 100, "pat": 10, "ebitda": 20, "ebit": 15, "operating_cash_flow": 13,
        "debt": 40, "equity": 50, "assets": 130, "liabilities": 80, "current_liabilities": 30, "cash": 20,
        "eps_inr": "2.50", "source": source(), "verified": True,
    }
    return FinancialYear.model_validate(values | overrides)


def test_financial_metrics_respect_basis_units_and_verification(config):
    statements = [
        annual(2024, revenue=8_000, unit="INR lakh", pat=800, equity=4_000, assets=11_000, current_liabilities=3_000),
        annual(2025, revenue=90, equity=40, assets=110, current_liabilities=30),
        annual(2026), annual(2026, basis="Standalone", revenue=900), annual(2026, revenue=999, verified=False),
    ]
    result = analyse_financials(statements, AS_OF, config)
    assert result.basis == "Consolidated"
    assert result.unverified
    assert result.years[0].amounts_cr["revenue"] == 80
    last = result.years[-1]
    assert last.amounts_cr["revenue"] == 100
    assert last.revenue_growth == pytest.approx(100 / 90 * 100 - 100)
    assert last.pat_growth == 0
    assert last.ebitda_margin == 20 and last.net_margin == 10
    assert last.debt_equity == .8
    assert last.roe == pytest.approx(10 / 45 * 100)
    assert last.roce == pytest.approx(15 / 90 * 100)
    assert last.year.eps_inr == 2.5
    assert result.revenue_cagr == pytest.approx(11.81, abs=.04)
    assert result.pat_cagr == pytest.approx(result.revenue_cagr)


def test_negative_earnings_and_invalid_denominators(config):
    report = analyse_financials([annual(2025, pat=-8, equity=-5), annual(2026, revenue=0, equity=0, pat=-3)],
                                AS_OF, config)
    final = report.years[-1]
    assert final.pat_growth is None
    assert final.net_margin is None
    assert final.roe is None
    assert final.debt_equity is None
    assert report.pat_cagr is None
    assert cagr(-1, 10, 2) is None
    assert ratio(None, 10) is None


def test_financial_factor_does_not_get_credit_for_missing_checks(config):
    ipo = issue(issue_price_inr=100)
    evidence = AnalysisInputs(financials=[
        annual(2025, equity=None, debt=None, assets=None, current_liabilities=None),
        annual(2026, revenue=110, pat=14, equity=None, debt=None, assets=None, current_liabilities=None),
    ])
    report = IPOAnalysisService([ipo]).analyse_ipo(ipo_identity(ipo), config, AS_OF, evidence=evidence)
    factor = next(f for f in report.suitability.factors if f.key == "financials")
    assert factor.maximum == 15
    assert factor.assessed_weight == pytest.approx(4 / 7 * 15)
    assert factor.awarded == pytest.approx(factor.assessed_weight)
    assert factor.status == "Partial"
    assert "Financial fundamentals (partial)" in report.suitability.missing


def test_relative_valuation_post_issue_eps_and_negative_pat(config):
    basis = issue_price(issue(issue_price_inr=100))
    capital = CapitalInputs(basis="Consolidated", post_issue_diluted_shares_cr=5,
                            post_issue_equity_cr=250, source=source())
    peers = [Peer(company=f"Fictional {idx}", pe=pe, pb=pair, source=source())
             for idx, (pe, pair) in enumerate(((10, 1), (20, 3), (30, 2)))]
    statements = analyse_financials([annual(2026, pat=20)], AS_OF, config)
    result = analyse_valuation(statements, capital, peers, basis, AS_OF, config)
    assert (result.eps, result.pe, result.pb, result.market_cap_cr, result.ev_ebitda) == (4, 25, 2, 500, 26)
    assert (result.peer_pe, result.peer_pb) == (20, 2)
    assert result.premium == 25
    assert result.classification == "Premium valuation"
    assert "diluted shares" in result.eps_basis
    loss = analyse_valuation(analyse_financials([annual(2026, pat=-8)], AS_OF, config),
                             capital, peers, basis, AS_OF, config)
    assert loss.pe is None
    assert loss.compared_metric == "P/B"
    assert loss.classification == "Comparable to peers"


def test_market_uses_trading_sessions_and_as_of(config):
    end = AS_OF.astimezone(INDIA).date()
    days = [end - timedelta(days=index) for index in range(100, -1, -1)
            if (end - timedelta(days=index)).weekday() < 5]
    rows = [MarketClose(series="Nifty 50", session=day, value=10_000 * 1.003**index,
                        source=source(datetime.combine(day, datetime.min.time(), INDIA) + timedelta(hours=16)))
            for index, day in enumerate(days)]
    rows.append(MarketClose(series="Nifty 50", session=end + timedelta(days=1), value=1, source=source(None)))
    catalog = [issue(listing_date=end - timedelta(days=index), listing_gain_percent=value)
               .model_copy(update={"slug": f"fictional-{index}"})
               for index, value in enumerate((18, 11, 10, 0, -10))]
    market = analyse_market(rows, catalog, AS_OF, config)
    assert market.classification == "Strongly bullish"
    assert market.returns_pct[20] == pytest.approx((1.003**20 - 1) * 100)
    assert market.returns_pct[60] == pytest.approx((1.003**60 - 1) * 100)
    assert market.volatility_pct == pytest.approx(0)
    assert market.moving_averages[50] is not None
    assert market.ipo_at_least_10_pct == 60
    assert market.ipo_median_pct == 10
    stale = analyse_market(rows[:-10], [], AS_OF, config)
    assert stale.stale and stale.classification == "Insufficient data"


def test_weights_schema_and_settings_roundtrip(config):
    assert StrategyConfig.model_validate_json(config.model_dump_json()) == config
    reordered = config.model_dump()
    reordered["weights"] = dict(reversed(list(config.weights.items())))
    assert StrategyConfig.model_validate(reordered).version == config.version
    with pytest.raises(ValidationError, match="total of 100"):
        StrategyConfig.model_validate(config.model_dump() | {"weights": config.weights | {"qib": 16}})
    with pytest.raises(ValidationError, match="strictly increasing"):
        StrategyConfig.model_validate(config.model_dump() | {"gmp_percent_thresholds": [5, 5, 15, 20]})
    with pytest.raises(ValidationError):
        StrategyConfig.model_validate(config.model_dump() | {"stop_loss_pct": 100})


def test_exit_prices_costs_tax_and_stop(config):
    config = StrategyConfig.model_validate(config.model_dump() | {
        "fixed_charges_inr": 50, "sell_fee_pct": 1, "tax_pct": 20, "stop_loss_pct": 5,
    })
    result = calculate_exit(ExitInputs(issue_price=100, lot_size=50, allotted_lots=2, listing_date=date(2026, 12, 15)),
                            config)
    assert result.investment == 10_000
    assert result.target_price == 110
    assert result.gross_profit == 1000
    assert result.target_transaction_charges == 160
    assert result.target_tax == 168
    assert result.net_profit == 672
    assert result.net_return_pct == Decimal("6.72")
    assert result.break_even_price == Decimal("101.52")
    assert result.net_target_price == Decimal("114.15")
    assert result.stop_loss_price == 95
    assert result.maximum_planned_loss == 645
    assert result.deadline == date(2027, 1, 14)
    with pytest.raises(ValidationError):
        ExitInputs(issue_price=0, lot_size=100)


def test_orchestrator_provider_failure_still_delivers_exit_and_risk(config):
    now = utc_now()
    ipo = IPO.attributed(IPOFields(name="Fictional issue", issue_price_inr=50, lot_size_shares=20), source(now, received=now),
                         "fictional-issue")
    provider = Mock()
    provider.detail.return_value = FeedResult(None, None, "Provider returned HTTP 503.")
    evidence = AnalysisInputs(disclosures=Disclosures(
        material_litigation=True, source=source(now, received=now),
    ))
    report = IPOAnalysisService([ipo], provider).analyse_ipo(ipo_identity(ipo), config, evidence=evidence)
    assert report.exit.target_price == 55
    assert report.exit.stop_loss_price is None
    assert report.risk.classification == "High"
    assert "503" in " ".join(report.messages)
    assert "Fictional issue" in report.to_markdown()
    assert IPOAnalysisReport.model_validate_json(report.model_dump_json()) == report


def test_as_of_keeps_provider_remote_requests_off_and_filters_sources(config):
    ipo = issue(issue_price_inr=100, lot_size_shares=25)
    provider = Mock()
    provider.detail_at.return_value = FeedResult(None, None)
    result = IPOAnalysisService([ipo], provider).analyse_ipo(ipo_identity(ipo), config, AS_OF - timedelta(hours=1))
    provider.detail.assert_not_called()
    provider.detail_at.assert_called_once()
    assert result.exit is None
    assert result.ipo.name == "IPO identity unavailable at cutoff"


def test_private_archive_and_public_snapshots_preserve_as_of(tmp_path):
    private = ResearchArchive(tmp_path / "private.sqlite")
    initial = GMPObservation(value_inr=18, source=source())
    revised = GMPObservation(value_inr=20, source=source(received=AS_OF + timedelta(minutes=1)))
    private.add("gmp", "first", initial, knowledge_time(initial.source), AS_OF)
    private.add("gmp", "first", revised, knowledge_time(revised.source), AS_OF + timedelta(minutes=1))
    private.add("gmp", "first", initial, knowledge_time(initial.source), AS_OF)
    assert private.entries("gmp", "first", AS_OF, GMPObservation) == [initial]
    assert private.entries("gmp", "second", AS_OF, GMPObservation) == []
    assert private.entries("gmp", "first", AS_OF + timedelta(minutes=1), GMPObservation) == [initial, revised]
    private.close()
    public = PublicCache(tmp_path / "cache.sqlite")
    with public.connect() as con:
        con.execute(
            "INSERT INTO public_feed (key, payload, fetched_at, attempted_at) VALUES (?, ?, ?, ?)",
            ("detail:test", '{"version":1}', AS_OF.isoformat(), AS_OF.isoformat()),
        )
    public.save("detail:test", '{"version":2}', AS_OF + timedelta(minutes=1))
    assert public.at("detail:test", AS_OF)[0] == '{"version":1}'
    assert public.at("detail:test", AS_OF + timedelta(minutes=1))[0] == '{"version":2}'
    assert DataAgent(public).detail_at("unknown-ipo", AS_OF).data is None


def test_rhp_extract_sections_and_financial_candidates():
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 50), "Objects of the issue and customer concentration.")
        page.insert_text((40, 75), "Restated consolidated financial statements")
        for y in (100, 125, 150, 175):
            page.draw_line((40, y), (360, y))
        for x in (40, 270, 360):
            page.draw_line((x, 100), (x, 175))
        for y, label, value in ((115, "Financial item", "FY 2026"),
                                (140, "Revenue from operations", "1,500"),
                                (165, "Profit after tax", "(12.34)")):
            page.insert_text((45, y), label)
            page.insert_text((280, y), value)
        data = pdf.tobytes()
    parsed = extract_pdf(data, "fictional-rhp.pdf")
    assert parsed.page_count == 1
    assert parsed.excerpts["Objects of the issue"][0][0] == 1
    assert parsed.excerpts["Customer concentration"][0][0] == 1
    assert parsed.excerpts["Financial statements"][0][0] == 1
    assert proposed_values(parsed.tables[1][0], 1) == {
        "revenue": 1500, "pat": -12.34,
    }
    with pytest.raises(ValueError, match="opened as a PDF"):
        extract_pdf(b"invalid file", "bad.pdf")


def test_phase_two_csv_native_index_and_verified_evidence():
    rows, errors = parse_evidence_csv(b'Date,Open,Close\n11-Dec-2026,20100,"20,102.21"\n',
                                     MarketClose, defaults={"series": "Nifty 50"})
    assert not errors and rows[0].value == 20102.21
    assert rows[0].session == date(2026, 12, 11)
    rows, errors = parse_evidence_csv(
        b"period_end,basis,unit,revenue,verified\n2026-03-31,Standalone,INR lakh,130,\n",
        FinancialYear,
    )
    assert not errors and not rows[0].verified
    assert rows[0].in_crore("revenue") == 1.3


def test_demo_spans_required_situations(config):
    records = demo_records(utc_now().astimezone(INDIA).date())
    service = IPOAnalysisService(records, market_catalog=demo_listing_sample())
    reports = {ipo.symbol: service.analyse_ipo(ipo_identity(ipo), config, evidence=demo_inputs(ipo))
               for ipo in records}
    assert reports["DEMOHC"].suitability.classification == "Strong strategy fit"
    assert reports["DEMOHC"].suitability.complete
    assert {factor.key: factor.awarded for factor in reports["DEMOHC"].suitability.factors} == config.weights
    assert reports["DEMOCL"].suitability.classification == "Moderate strategy fit"
    assert reports["DEMOVC"].risk.classification == "High"
    assert reports["DEMOOT"].suitability.classification == "Insufficient data"
    strong = records[0]
    evidence = demo_inputs(strong)
    evidence.disclosures = Disclosures(material_litigation=True, source=evidence.disclosures.source)
    risky = service.analyse_ipo(ipo_identity(strong), config, evidence=evidence)
    assert risky.suitability.classification == "Strong strategy fit"
    assert risky.risk.classification == "High"
