from datetime import datetime

from pydantic import BaseModel

from config.strategy import FACTORS, StrategyConfig
from data_sources.analysis_models import Reference
from services.demand import DemandCategory, GMPResult, SubscriptionResult
from services.fundamentals import FinancialResult, ValuationResult
from services.market import MarketResult


LABELS = {
    "gmp_percent": "GMP percentage", "gmp_trend": "GMP trend", "qib": "QIB subscription",
    "nii": "NII subscription", "retail": "Retail subscription", "valuation": "Company valuation",
    "financials": "Financial fundamentals", "market": "Market sentiment",
}


class FactorScore(BaseModel):
    key: str
    label: str
    observed: str
    maximum: float
    assessed_weight: float
    awarded: float | None
    reason: str
    sources: list[Reference]
    observed_at: datetime | None
    status: str


class Suitability(BaseModel):
    available_points: float
    assessed_weight: float
    coverage_pct: float
    normalised_score: float | None
    lower_bound: float
    upper_bound: float
    classification: str
    complete: bool
    missing: list[str]
    factors: list[FactorScore]


def gmp_fraction(value: float, levels: tuple[float, float, float, float]) -> float:
    low, medium, high, top = levels
    if value < 0:
        return 0
    if value < low:
        return 0.15
    if value < medium:
        return 0.30
    if value < high:
        return 0.50
    if value <= top:
        return 0.75
    return 1


def build_suitability(factors: list[FactorScore], config: StrategyConfig) -> Suitability:
    relevant = [factor for factor in factors if factor.maximum > 0]
    known = [factor for factor in relevant if factor.awarded is not None]
    weight = sum(factor.assessed_weight for factor in known)
    points = sum(factor.awarded for factor in known)
    enough = weight > 0 and weight + 1e-8 >= config.minimum_coverage
    normalised = min(100, points / weight * 100) if enough else None
    classification = "Insufficient data"
    if normalised is not None:
        weak, moderate, strong = config.fit_thresholds
        classification = "Poor strategy fit"
        for threshold, label in ((weak, "Weak"), (moderate, "Moderate"), (strong, "Strong")):
            if normalised + 1e-8 >= threshold:
                classification = f"{label} strategy fit"
    return Suitability(
        available_points=points, assessed_weight=weight, coverage_pct=min(100, weight),
        normalised_score=normalised, lower_bound=points, upper_bound=min(100, points + 100 - weight),
        classification=classification, complete=abs(100 - weight) <= 1e-8,
        missing=[
            factor.label if factor.awarded is None else f"{factor.label} (partial)"
            for factor in relevant if factor.assessed_weight + 1e-8 < factor.maximum
        ], factors=factors,
    )


def score_ipo(config: StrategyConfig, gmp: GMPResult, subscription: SubscriptionResult,
              financial: FinancialResult, valuation: ValuationResult, market: MarketResult) -> Suitability:
    scores: dict[str, FactorScore] = {}

    def add(key, observed, fraction, reason, status, sources=(), assessed_fraction=1):
        weight = config.weights[key]
        assessed = weight * assessed_fraction if fraction is not None else 0
        scores[key] = FactorScore(
            key=key, label=LABELS[key], maximum=weight, observed=observed,
            assessed_weight=assessed, awarded=assessed * fraction if fraction is not None and weight else None,
            reason=reason, status=status if weight else "Disabled",
            sources=list(sources), observed_at=next((source.observed_at for source in sources if source.observed_at), None),
        )

    gmp_sources = [gmp.latest.source] if gmp.latest else []
    if gmp.price_basis:
        gmp_sources.append(gmp.price_basis.source)
    pct_status = gmp.status if gmp.percent is not None else "Missing"
    add("gmp_percent", f"{gmp.percent:+.2f}%" if gmp.percent is not None else "Unavailable",
        gmp_fraction(gmp.percent, config.gmp_percent_thresholds) if pct_status == "Available" else None,
        gmp.explanation, pct_status, gmp_sources)
    trend_status = gmp.status if gmp.slope_pp_day is not None else "Missing"
    trend_points = {"Strongly increasing": 1, "Increasing": .75, "Stable": .50,
                    "Decreasing": .25, "Strongly decreasing": 0}
    add("gmp_trend", gmp.trend, trend_points.get(gmp.trend) if trend_status == "Available" else None,
        gmp.explanation if gmp.slope_pp_day is not None else "Three dated GMP observations in seven days are needed.",
        trend_status, gmp_sources)
    for key in ("qib", "nii", "retail"):
        item = subscription.categories.get(key, DemandCategory())
        fraction = {"Weak": 0, "Moderate": .45, "Strong": .75, "Very strong": 1}.get(item.band)
        reason = f"{item.band} demand. Publication status {item.publication_status.lower()}."
        if item.status == "Provisional":
            reason += " Early or unconfirmed weak demand is excluded from scoring."
        elif item.status == "Conflicting":
            reason += " Comparable publications disagree."
        add(key, f"{item.value:g}×" if item.value is not None else "Unavailable",
            fraction if item.status == "Available" else None, reason, item.status,
            [item.source] if item.source else [])
    valuation_points = {"Discounted relative to peers": 1, "Comparable to peers": .75,
                        "Premium valuation": .40, "Significant valuation premium": 0}
    valuation_fraction = valuation_points.get(valuation.classification)
    add("valuation", valuation.classification, valuation_fraction, valuation.explanation,
        "Available" if valuation_fraction is not None else "Missing", valuation.sources)
    financial_fraction = financial.strength_fraction if not financial.stale else None
    add("financials", f"{len(financial.strengths)} thresholds met; {len(financial.weaknesses)} missed",
        financial_fraction, "; ".join(financial.strengths + financial.weaknesses
                                      + [f"Unavailable: {label}" for label in financial.unknown])
        or "Verified financial ratios are unavailable.",
        "Stale" if financial.stale else ("Available" if financial.completeness == 100 else "Partial")
        if financial_fraction is not None else "Missing",
        [year.year.source for year in reversed(financial.years)], financial.completeness / 100)
    market_points = {"Strongly bullish": 1, "Bullish": .75, "Neutral": .50,
                     "Bearish": .25, "Strongly bearish": 0}
    market_fraction = market_points.get(market.classification)
    add("market", market.classification, market_fraction, market.explanation,
        "Stale" if market.stale else "Available" if market_fraction is not None else "Missing",
        [market.source] if market.source else [])
    return build_suitability([scores[key] for key in FACTORS], config)
