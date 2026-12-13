from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from config.strategy import StrategyConfig
from data_sources.analysis_models import Disclosures, Reference
from data_sources.models import IPO
from services.demand import DemandCategory, GMPResult, SubscriptionResult
from services.fundamentals import FinancialResult, ValuationResult
from services.market import MarketResult
from services.scoring import Suitability


Severity = Literal["informational", "low", "moderate", "high", "critical"]
ORDER = {level: index for index, level in enumerate(("informational", "low", "moderate", "high", "critical"))}


class RiskFlag(BaseModel):
    name: str
    category: str
    description: str
    severity: Severity
    evidence: str
    sources: list[Reference]
    verify: str


class RiskResult(BaseModel):
    classification: Literal["Low", "Moderate", "High", "Unknown"]
    flags: list[RiskFlag]


def analyse_risk(ipo: IPO, as_of: datetime, config: StrategyConfig, gmp: GMPResult,
                 demand: SubscriptionResult, financial: FinancialResult, valuation: ValuationResult,
                 market: MarketResult, score: Suitability, disclosure: Disclosures | None,
                 unreviewed_pdf: bool) -> RiskResult:
    flags: list[RiskFlag] = []

    def add(name, category, severity, detail, evidence, sources, verify):
        flags.append(RiskFlag(name=name, category=category, severity=severity, description=detail,
                              evidence=evidence, sources=[source for source in sources if source], verify=verify))

    def field_source(field):
        source = ipo.sources.get(field)
        return Reference.from_source(source) if source else None

    if gmp.latest is not None:
        evidence = f"₹{gmp.latest.value_inr:g} per share"
        sources = [gmp.latest.source]
        if gmp.status == "Available" and gmp.latest.value_inr < 0:
            add("Negative GMP", "Demand", "high", "The unofficial quote is below the offer price.",
                evidence, sources, "Check the quote date and at least one independent source.")
        if gmp.status == "Available" and gmp.trend == "Strongly decreasing":
            add("Rapidly declining GMP", "Demand", "high", "The unofficial premium is falling rapidly.",
                f"{gmp.slope_pp_day:.2f} percentage points per day", sources, "Recheck the dated GMP series.")
        if gmp.status in ("Stale", "Time unavailable"):
            add("GMP freshness uncertain", "Data", "low", "The GMP measurement is stale or undated.",
                gmp.status, sources, "Obtain a current timestamped GMP reading.")
    for key, label in (("qib", "Weak final institutional demand"), ("overall", "Weak final overall demand")):
        item = demand.categories.get(key, DemandCategory())
        if item.publication_status == "Final" and item.status == "Available" and item.band == "Weak":
            add(label, "Demand", "high" if key == "qib" else "moderate",
                "The final multiple is below the configured weak-demand boundary.",
                f"{item.value:g}×", [item.source], "Check the exchange's final subscription report.")
    missing_demand = [key.upper() for key in ("qib", "nii", "retail", "overall")
                      if demand.categories.get(key, DemandCategory()).status != "Available"]
    if missing_demand:
        add("Incomplete subscription evidence", "Data", "informational",
            "Some subscription readings are missing, provisional, disputed or stale.",
            ", ".join(missing_demand), [], "Check the exchange report and publication time.")
    for conflict in demand.conflicts:
        add("Conflicting subscription readings", "Data", "moderate",
            "Providers disagree for comparable publications.", conflict,
            list({row.source.name: row.source for row in demand.history}.values()),
            "Compare the exact category definition and official publication timestamp.")

    if not financial.years or financial.stale or financial.unknown:
        detail = "Latest annual period is stale" if financial.stale else ", ".join(financial.unknown)
        add("Incomplete financial evidence", "Data", "informational",
            "The financial assessment has limited coverage.", detail,
            [row.year.source for row in financial.years], "Confirm recent audited statements and units.")
    if unreviewed_pdf or financial.unverified:
        add("Unverified RHP extraction", "Data", "moderate", "Extracted figures need human review.",
            "Unreviewed page or statement", [], "Check the document pages and confirm every submitted figure.")
    if financial.years and not financial.stale:
        last = financial.years[-1]
        src = [last.year.source]
        amounts = last.amounts_cr
        prior = financial.years[-2].amounts_cr if len(financial.years) >= 2 else {}
        checks = (
            ("Declining revenue", last.revenue_growth is not None and last.revenue_growth < 0,
             f"YoY revenue growth {last.revenue_growth}%", "moderate"),
            ("Declining profitability", amounts["pat"] is not None and prior.get("pat") is not None
             and amounts["pat"] < prior["pat"], f"PAT {prior.get('pat')} → {amounts['pat']} crore", "high"),
            ("Loss-making latest period", amounts["pat"] is not None and amounts["pat"] < 0,
             f"PAT ₹{amounts['pat']} crore", "high"),
            ("Negative operating cash flow", amounts["operating_cash_flow"] is not None
             and amounts["operating_cash_flow"] < 0, f"₹{amounts['operating_cash_flow']} crore", "high"),
            ("High debt / equity", last.debt_equity is not None
             and last.debt_equity > config.financial.max_debt_equity,
             f"{last.debt_equity}×; configured reference {config.financial.max_debt_equity:g}×", "high"),
        )
        for name, triggered, evidence, severity in checks:
            if triggered:
                add(name, "Financial", severity, "Verified statements crossed the risk threshold.",
                    evidence, src, "Check the annual statements and relevant industry comparables.")
        profits = [row.amounts_cr["pat"] for row in financial.years]
        if len(profits) >= 3 and all(value is not None for value in profits):
            changes = [current - previous for previous, current in zip(profits, profits[1:])]
            if min(changes) < 0 < max(changes):
                add("Inconsistent profit trajectory", "Financial", "moderate",
                    "PAT moved in both directions across the selected annual periods.",
                    " → ".join(f"₹{value:g} crore" for value in profits),
                    [row.year.source for row in financial.years], "Investigate exceptional items and seasonality.")
    if valuation.classification == "Significant valuation premium":
        add("Significant valuation premium", "Valuation", "high", valuation.explanation,
            f"{valuation.premium:+.2f}% versus peer {valuation.compared_metric}",
            valuation.sources, "Verify peer comparability, price basis and diluted share count.")
    elif valuation.premium is None:
        add("Unsupported relative valuation", "Valuation", "informational", valuation.explanation,
            valuation.classification, valuation.sources, "Provide post-issue information and dated peer multiples.")
    total = ipo.issue_size_cr
    size_fields = ("issue_size_cr",)
    if total is None and ipo.fresh_issue_cr is not None and ipo.ofs_cr is not None:
        total = ipo.fresh_issue_cr + ipo.ofs_cr
        size_fields = ("fresh_issue_cr", "ofs_cr")
    for key, label, threshold, high in (
        ("ofs_cr", "High offer-for-sale share", config.financial.high_ofs_share, True),
        ("fresh_issue_cr", "Limited fresh capital", config.financial.min_fresh_share, False),
    ):
        amount = getattr(ipo, key)
        if amount is not None and total and amount <= total:
            share = float(amount / total * 100)
            if (high and share >= threshold) or (not high and share <= threshold):
                add(label, "Issue structure", "moderate", "Offer composition crossed the configured threshold.",
                    f"{share:.1f}% of issue size",
                    [field_source(field) for field in dict.fromkeys((key, *size_fields))],
                    "Check the final division of fresh issue and offer for sale.")
    if disclosure and disclosure.source.known_at(as_of):
        for triggered, name, severity, proof in (
            (disclosure.proceeds_clear is False, "Unclear utilisation of proceeds", "moderate", "Unclear use of proceeds"),
            (disclosure.top_customer_pct is not None and disclosure.top_customer_pct >= config.financial.min_customer_share,
             "Significant customer concentration", "high", f"Largest customer {disclosure.top_customer_pct}%"),
            (disclosure.material_litigation is True, "Material litigation", "high", "Material litigation identified"),
        ):
            if triggered:
                add(name, "Issue structure", severity, "The reviewed disclosure indicates a risk.",
                    f"{proof}. {disclosure.note or ''}".strip(), [disclosure.source],
                    "Review the cited filing section and subsequent updates.")
    if market.classification in ("Bearish", "Strongly bearish"):
        add("Bearish market", "Market", "moderate", market.explanation, market.classification,
            [market.source], "Review the latest Nifty 50 closing data.")
    if not market.sector_stale and market.sector_return_pct is not None and market.sector_return_pct <= config.market.weak_sector_return:
        add("Weak sector momentum", "Market", "moderate", "The selected sector index fell over 20 sessions.",
            f"{market.sector_index} {market.sector_return_pct:+.2f}%", [market.sector_source],
            "Confirm the index represents the issuer's business.")
    if not market.stale and market.volatility_pct is not None and market.volatility_pct >= config.market.high_volatility:
        add("High market volatility", "Market", "moderate", "Annualised 20-session volatility is elevated.",
            f"{market.volatility_pct:.2f}%", [market.source], "Confirm the latest closes and current volatility.")
    if market.ipo_median_pct is not None and market.ipo_median_pct < config.market.weak_ipo_median:
        add("Weak recent IPO performance", "Market", "moderate", "The recent mainboard listing sample is weak.",
            f"Median {market.ipo_median_pct:.2f}% across {market.ipo_sample_size} issues", market.ipo_sources,
            "Verify the provider's listing-return definition and sample coverage.")
    if ipo.board == "SME":
        add("SME liquidity exposure", "Market", "moderate", "Order-book liquidity may be limited after listing.",
            "SME board; trading liquidity has not been measured", [field_source("board")],
            "Review market-lot requirements and actual trading depth when available.")

    flags.sort(key=lambda item: -ORDER[item.severity])
    severity = ORDER[flags[0].severity] if flags else 0
    if severity >= ORDER["high"]:
        classification = "High"
    elif severity >= ORDER["moderate"]:
        classification = "Moderate"
    elif not score.complete or not financial.years:
        classification = "Unknown"
    else:
        classification = "Low"
    return RiskResult(classification=classification, flags=flags)
