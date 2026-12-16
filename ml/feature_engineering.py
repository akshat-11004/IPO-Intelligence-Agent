from math import isfinite, log1p
from datetime import timedelta
from statistics import median
from typing import Any

from agents.ipo_analysis import IPOAnalysisReport
from data_sources.analysis_models import Reference
from data_sources.models import INDIA
from services.demand import issue_price


GROUPS = {
    "recent": ("prior_ipo_count", "prior_ipo_median", "prior_ipo_hit_rate", "prior_ipo_spread"),
    "structure": ("band_low", "band_high", "lot_size", "issue_size_log", "investment_log", "fresh_pct", "ofs_pct", "band_width_pct", "sector", "industry"),
    "gmp": ("gmp_pct", "gmp_avg3", "gmp_avg5", "gmp_avg7", "gmp_slope", "gmp_volatility_pct",
            "gmp_change_pp", "gmp_max_pct", "gmp_min_pct", "gmp_momentum", "gmp_available"),
    "subscription": ("qib_log", "nii_log", "retail_log", "overall_log", "qib_growth", "nii_growth",
                     "retail_growth", "overall_growth", "qib_retail", "nii_retail", "hours_remaining"),
    "financial": ("revenue_growth", "revenue_cagr", "profit_growth", "profit_cagr", "ebitda_margin",
                  "net_margin", "operating_cash_flow_cr", "debt_equity", "roe", "roce", "pe", "peer_pe",
                  "valuation_premium", "pb", "ev_ebitda"),
    "market": ("nifty_10", "nifty_vs_ma20", "nifty_vs_ma50", "nifty_5", "nifty_20", "nifty_60", "sector_20", "volatility", "vix", "recent_ipo_median",
               "recent_ipo_success", "recent_demand"),
    "heuristic": ("suitability", "coverage", "risk", "points_gmp_percent", "points_gmp_trend", "points_qib",
                  "points_nii", "points_retail", "points_valuation", "points_financials", "points_market"),
}
FEATURES = tuple(field for fields in GROUPS.values() for field in fields)
CATEGORICAL = {"sector", "industry", "risk"}
EXPERIMENTS = {
    "recent_listings": ("recent",),
    "basic": ("structure", "market", "recent"),
    "demand": ("structure", "market", "recent", "subscription"),
    "financials": ("structure", "market", "recent", "subscription", "financial"),
    "gmp": ("gmp",),
    "subscription": ("subscription",),
    "fundamentals_market": ("financial", "market"),
    "all": ("structure", "gmp", "subscription", "financial", "market"),
    "without_gmp": ("structure", "subscription", "financial", "market"),
    "with_heuristic": tuple(GROUPS),
}
# Missingness indicators can assist fitted models but do not count as observed inputs.
INDICATORS = {"gmp_available", "coverage"}


def ratio(a, b, factor=1):
    if a is None or b is None or b <= 0:
        return None
    return float(a) / float(b) * factor


def log_value(value):
    return log1p(float(value)) if value is not None and value >= 0 else None


def prior_listings(catalog, as_of):
    """Summarise up to ten recent listings, keeping ties on the same date together."""
    today = as_of.astimezone(INDIA).date()
    samples = {}
    for item in catalog:
        if (item.board != "Mainboard" or item.listing_gain_percent is None or not item.listing_date
                or not today - timedelta(days=90) <= item.listing_date < today):
            continue
        sources = [item.sources.get(key) for key in ("board", "listing_date", "listing_gain_percent")]
        if all(source and Reference.from_source(source).known_at(as_of) for source in sources):
            samples[item.slug or (item.name.casefold(), item.listing_date)] = (
                item.listing_date, float(item.listing_gain_percent)
            )
    if not samples:
        return {}
    ordered = sorted(samples.values(), reverse=True)
    boundary = ordered[min(9, len(ordered) - 1)][0]
    gains = [value for day, value in ordered if day >= boundary]
    result = {"prior_ipo_count": len(samples)}
    if len(gains) >= 3:
        centre = median(gains)
        result.update(prior_ipo_median=centre, prior_ipo_hit_rate=sum(g >= 10 for g in gains) / len(gains),
                      prior_ipo_spread=median(abs(g - centre) for g in gains))
    return result


def recent_subscription(catalog, as_of, days):
    today = as_of.astimezone(INDIA).date()
    samples = {}
    for item in catalog:
        source = item.sources.get("subscription_times")
        if (item.board == "Mainboard" and item.listing_date and today - timedelta(days=days) <= item.listing_date < today
                and item.subscription_times is not None and source and Reference.from_source(source).known_at(as_of)):
            samples[item.slug or (item.name, item.listing_date)] = float(item.subscription_times)
    return median(samples.values()) if len(samples) >= 5 else None


def features(report: IPOAnalysisReport, catalog=()) -> dict[str, Any]:
    ipo, gmp, valuation, market = report.ipo, report.gmp, report.valuation, report.market
    basis = issue_price(ipo)
    price = basis.price if basis else None
    size = ipo.issue_size_cr
    lot = ipo.minimum_application_lots or (1 if ipo.board == "Mainboard" else None)
    investment = (price * ipo.lot_size_shares * lot if price and ipo.lot_size_shares and lot else None)
    result = {
        **prior_listings(catalog, report.as_of),
        "band_low": ipo.price_band_min_inr, "band_high": ipo.price_band_max_inr, "lot_size": ipo.lot_size_shares,
        "issue_size_log": log_value(size), "investment_log": log_value(investment),
        "fresh_pct": ratio(ipo.fresh_issue_cr, size, 100), "ofs_pct": ratio(ipo.ofs_cr, size, 100),
        "band_width_pct": ratio(ipo.price_band_max_inr - ipo.price_band_min_inr, ipo.price_band_min_inr, 100)
        if ipo.price_band_max_inr and ipo.price_band_min_inr else None,
        "sector": ipo.sector, "industry": ipo.industry, "gmp_available": float(gmp.status == "Available" and price is not None),
    }
    if gmp.status == "Available" and price:
        result.update(
            gmp_pct=gmp.percent, gmp_slope=gmp.slope_pp_day, gmp_volatility_pct=ratio(gmp.volatility_inr, price, 100),
            gmp_change_pp=gmp.change_pp, gmp_max_pct=ratio(gmp.maximum_inr, price, 100),
            gmp_min_pct=ratio(gmp.minimum_inr, price, 100),
            **{f"gmp_avg{days}": ratio(gmp.averages_inr.get(days), price, 100) for days in (3, 5, 7)},
        )
        short, long = result["gmp_avg3"], result["gmp_avg7"]
        result["gmp_momentum"] = short - long if short is not None and long is not None else None
    demand = {}
    current_times = []
    for label, reading in report.subscription.categories.items():
        if reading.status != "Available":
            continue
        demand[label] = reading.value
        result[f"{label}_log"] = log_value(reading.value)
        result[f"{label}_growth"] = reading.growth_pct
        if reading.source and reading.source.observed_at:
            current_times.append(reading.source.observed_at)
    result["qib_retail"] = ratio(demand.get("qib"), demand.get("retail"))
    result["nii_retail"] = ratio(demand.get("nii"), demand.get("retail"))
    if current_times and ipo.close_date:
        from ml.config import cutoff
        result["hours_remaining"] = max(0, (cutoff(ipo.close_date) - max(current_times)).total_seconds() / 3600)
    financial = report.financials
    if financial.years and not financial.stale:
        recent = financial.years[-1]
        result.update(
            revenue_growth=recent.revenue_growth, revenue_cagr=financial.revenue_cagr,
            profit_growth=recent.pat_growth, profit_cagr=financial.pat_cagr, ebitda_margin=recent.ebitda_margin,
            net_margin=recent.net_margin, operating_cash_flow_cr=recent.amounts_cr["operating_cash_flow"],
            debt_equity=recent.debt_equity, roe=recent.roe, roce=recent.roce,
        )
    result.update(pe=valuation.pe, peer_pe=valuation.peer_pe, valuation_premium=valuation.premium,
                  pb=valuation.pb, ev_ebitda=valuation.ev_ebitda)
    if not market.stale:
        result.update({f"nifty_{days}": market.returns_pct.get(days) for days in (5, 20, 60)})
        from services.market import session_return
        nifty = [point for point in market.history if point.series == "Nifty 50"]
        result["nifty_10"] = session_return(nifty, 10)
        for length in (20, 50):
            average = market.moving_averages.get(length)
            if nifty and average:
                result[f"nifty_vs_ma{length}"] = 100 * (nifty[-1].value / average - 1)
        result["volatility"] = market.volatility_pct
    result.update(
        sector_20=None if market.sector_stale else market.sector_return_pct,
        vix=None if market.vix_stale else market.vix, recent_ipo_median=market.ipo_median_pct,
        recent_ipo_success=market.ipo_at_least_10_pct,
        recent_demand=recent_subscription(catalog, report.as_of, report.strategy.market.recent_ipo_days),
        suitability=report.suitability.normalised_score,
        risk=report.risk.classification if report.risk.classification != "Unknown" else None,
        coverage=report.suitability.coverage_pct,
        **{f"points_{item.key}": item.awarded for item in report.suitability.factors},
    )
    return {key: value if not isinstance(value, float) or isfinite(value) else None
            for key in FEATURES for value in [result.get(key)]}


def observed(values, columns=FEATURES):
    return [key for key in columns if key not in INDICATORS and values.get(key) is not None]
