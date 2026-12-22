from datetime import datetime
from statistics import mean, median

from pydantic import BaseModel, Field

from config.strategy import StrategyConfig
from data_sources.analysis_models import (
    Basis,
    CapitalInputs,
    FinancialYear,
    Peer,
    Reference,
)
from data_sources.models import INDIA
from services.demand import PriceBasis

MONEY_FIELDS = (
    "revenue", "pat", "ebitda", "ebit", "operating_cash_flow", "debt", "equity",
    "assets", "liabilities", "current_liabilities", "cash",
)


def ratio(numerator: float | None, denominator: float | None, multiplier: float = 1) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator * multiplier


def growth(current: float | None, previous: float | None) -> float | None:
    relative = ratio(current, previous)
    return (relative - 1) * 100 if relative is not None else None


def cagr(last: float | None, first: float | None, years: int) -> float | None:
    relative = ratio(last, first)
    if relative is None or relative < 0 or years <= 0:
        return None
    return (relative ** (1 / years) - 1) * 100


class StatementResult(BaseModel):
    year: FinancialYear
    amounts_cr: dict[str, float | None]
    revenue_growth: float | None = None
    pat_growth: float | None = None
    ebitda_margin: float | None = None
    net_margin: float | None = None
    debt_equity: float | None = None
    roe: float | None = None
    roce: float | None = None


class FinancialResult(BaseModel):
    basis: Basis | None = None
    years: list[StatementResult] = Field(default_factory=list)
    revenue_cagr: float | None = None
    pat_cagr: float | None = None
    completeness: float = 0
    strength_fraction: float | None = None
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    unverified: bool = False
    stale: bool = False


def capital_employed(amounts: dict[str, float | None]) -> float | None:
    assets, liabilities = amounts["assets"], amounts["current_liabilities"]
    return assets - liabilities if assets is not None and liabilities is not None else None


def average_positive(first: float | None, second: float | None) -> float | None:
    return mean((first, second)) if first is not None and second is not None and min(first, second) > 0 else None


def analyse_financials(rows: list[FinancialYear], as_of: datetime, config: StrategyConfig) -> FinancialResult:
    today = as_of.astimezone(INDIA).date()
    known = sorted((row for row in rows if row.period_end <= today and row.source.known_at(as_of)),
                   key=lambda row: (row.period_end, row.source.observed_at or row.source.retrieved_at,
                                    row.source.retrieved_at))
    result = FinancialResult(unverified=any(not row.verified for row in known))
    verified = [row for row in known if row.verified]
    if not verified:
        result.unknown = ["Verified annual statements"]
        return result
    latest_period = verified[-1].period_end
    available = {row.basis for row in verified if row.period_end == latest_period}
    result.basis = next(b for b in ("Consolidated", "Standalone", "Restated as filed") if b in available)
    selected = {row.period_end: row for row in verified if row.basis == result.basis}
    for row in list(selected.values())[-3:]:
        amounts = {field: row.in_crore(field) for field in MONEY_FIELDS}
        prior = result.years[-1] if result.years else None
        consecutive = prior and 300 <= (row.period_end - prior.year.period_end).days <= 430
        previous = prior.amounts_cr if consecutive else dict.fromkeys(MONEY_FIELDS)
        result.years.append(StatementResult(
            year=row, amounts_cr=amounts, revenue_growth=growth(amounts["revenue"], previous["revenue"]),
            pat_growth=growth(amounts["pat"], previous["pat"]),
            ebitda_margin=ratio(amounts["ebitda"], amounts["revenue"], 100),
            net_margin=ratio(amounts["pat"], amounts["revenue"], 100),
            debt_equity=ratio(amounts["debt"], amounts["equity"]),
            roe=ratio(amounts["pat"], average_positive(amounts["equity"], previous["equity"]), 100),
            roce=ratio(amounts["ebit"], average_positive(capital_employed(amounts), capital_employed(previous)), 100),
        ))
    first, last = result.years[0], result.years[-1]
    elapsed = (last.year.period_end - first.year.period_end).days
    if elapsed >= 300:
        result.revenue_cagr = cagr(last.amounts_cr["revenue"], first.amounts_cr["revenue"], elapsed / 365.25)
        result.pat_cagr = cagr(last.amounts_cr["pat"], first.amounts_cr["pat"], elapsed / 365.25)
    result.stale = (today - last.year.period_end).days > config.freshness.financial_days
    targets = config.financial
    checks = [
        ("Revenue growth", last.revenue_growth, targets.min_revenue_growth, ">="),
        ("Profit growth", last.pat_growth, targets.min_pat_growth, ">="),
        ("Net margin", last.net_margin, targets.min_net_margin, ">="),
        ("Operating cash flow (₹ crore)", last.amounts_cr["operating_cash_flow"], 0, ">"),
        ("Debt / equity", last.debt_equity, targets.max_debt_equity, "<="),
        ("Return on equity", last.roe, targets.min_roe, ">="),
        ("Return on capital employed", last.roce, targets.min_roce, ">="),
    ]
    for label, value, threshold, operator in checks:
        if value is None:
            result.unknown.append(label)
            continue
        passed = {">": value > threshold, ">=": value >= threshold, "<=": value <= threshold}[operator]
        (result.strengths if passed else result.weaknesses).append(
            f"{label} {value:.2f} versus threshold {operator} {threshold:g}"
        )
    size = len(result.strengths) + len(result.weaknesses)
    result.completeness = 100 * size / len(checks)
    if size >= 4 and last.amounts_cr["pat"] is not None and last.amounts_cr["operating_cash_flow"] is not None:
        result.strength_fraction = len(result.strengths) / size
    return result


class ValuationResult(BaseModel):
    eps: float | None = None
    eps_basis: str | None = None
    pe: float | None = None
    pb: float | None = None
    market_cap_cr: float | None = None
    ev_ebitda: float | None = None
    peer_pe: float | None = None
    peer_pb: float | None = None
    pe_premium: float | None = None
    pb_premium: float | None = None
    premium: float | None = None
    compared_metric: str | None = None
    classification: str = "Insufficient data"
    peers: list[Peer] = Field(default_factory=list)
    sources: list[Reference] = Field(default_factory=list)
    explanation: str = "Post-issue capital and comparable peer inputs are needed."


def analyse_valuation(financials: FinancialResult, capital: CapitalInputs | None, peers: list[Peer],
                      basis: PriceBasis | None, as_of: datetime, config: StrategyConfig) -> ValuationResult:
    result = ValuationResult()
    today = as_of.astimezone(INDIA).date()
    valid_peers = {
        peer.company.casefold(): peer for peer in sorted(
            peers, key=lambda peer: (peer.source.observed_at or peer.source.retrieved_at, peer.source.retrieved_at)
        )
        if peer.source.known_at(as_of) and peer.source.observed_at
        and (today - peer.source.observed_at.astimezone(INDIA).date()).days <= config.freshness.valuation_days
    }
    result.peers = list(valid_peers.values())
    pe = [peer.pe for peer in result.peers if peer.pe is not None]
    pb = [peer.pb for peer in result.peers if peer.pb is not None]
    result.peer_pe = median(pe) if pe else None
    result.peer_pb = median(pb) if pb else None
    last = financials.years[-1] if financials.years else None
    if not capital or basis is None or not capital.source.known_at(as_of):
        return result
    result.sources.extend((basis.source, capital.source))
    shares = capital.post_issue_diluted_shares_cr
    price = basis.price
    result.market_cap_cr = price * shares if shares is not None else None
    result.pb = ratio(result.market_cap_cr, capital.post_issue_equity_cr)
    result.eps = capital.post_issue_diluted_eps_inr
    result.eps_basis = "Disclosed post-issue diluted EPS" if result.eps is not None else None
    loss_making = False
    if last and last.year.basis == capital.basis and not financials.stale:
        result.sources.append(last.year.source)
        amounts = last.amounts_cr
        pat = amounts["pat"]
        loss_making = pat is not None and pat <= 0
        if result.eps is None:
            result.eps = ratio(pat, shares)
            if result.eps is not None:
                result.eps_basis = "Latest verified PAT / post-issue diluted shares (pro forma)"
        debt, cash = amounts["debt"], amounts["cash"]
        if debt is not None and cash is not None and result.market_cap_cr is not None:
            ev = result.market_cap_cr + debt - cash
            result.ev_ebitda = ratio(ev, amounts["ebitda"]) if ev > 0 else None
    result.pe = ratio(price, result.eps) if not loss_making else None
    result.pe_premium = growth(result.pe, result.peer_pe)
    result.pb_premium = growth(result.pb, result.peer_pb)
    if result.pe_premium is not None:
        result.premium, result.compared_metric = result.pe_premium, "P/E"
        result.sources.extend(peer.source for peer in result.peers if peer.pe is not None)
    elif result.pb_premium is not None:
        result.premium, result.compared_metric = result.pb_premium, "P/B"
        result.sources.extend(peer.source for peer in result.peers if peer.pb is not None)
    loss = "Earnings are non-positive. P/E is unavailable. " if loss_making or (
        result.eps is not None and result.eps <= 0) else ""
    if result.premium is None:
        result.explanation = loss + "A meaningful issuer multiple and a current peer median are needed."
        return result
    comparable, significant = config.valuation_thresholds
    if result.premium < -comparable:
        result.classification = "Discounted relative to peers"
    elif result.premium <= comparable:
        result.classification = "Comparable to peers"
    elif result.premium < significant:
        result.classification = "Premium valuation"
    else:
        result.classification = "Significant valuation premium"
    result.explanation = (
        f"{loss}{result.compared_metric} is {result.premium:+.2f}% relative to the peer median."
        f" The comparison uses {basis.label.lower()} and measures relative valuation."
    )
    return result
