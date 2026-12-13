import logging
import sqlite3
from collections.abc import Callable, Iterable
from datetime import datetime

from pydantic import AwareDatetime, BaseModel

from agents.data_agent import DataAgent
from config.strategy import StrategyConfig, default_strategy
from data_sources.analysis_models import AnalysisInputs, GMPObservation, Reference
from data_sources.analysis_provider import catalog_subscription, published_detail, published_snapshot
from data_sources.base_provider import ProviderError
from data_sources.ipo_provider import NAME
from data_sources.models import INDIA, IPO, utc_now
from services.demand import GMPResult, SubscriptionResult, analyse_gmp, analyse_subscription, issue_price
from services.exit_strategy import ExitInputs, ExitResult, calculate_exit
from services.fundamentals import FinancialResult, ValuationResult, analyse_financials, analyse_valuation
from services.market import MarketResult, analyse_market
from services.risk import RiskResult, analyse_risk
from services.scoring import Suitability, score_ipo


class IPOAnalysisReport(BaseModel):
    ipo_id: str
    ipo: IPO
    as_of: AwareDatetime
    status: str
    strategy_version: str
    strategy: StrategyConfig
    gmp: GMPResult
    subscription: SubscriptionResult
    financials: FinancialResult
    valuation: ValuationResult
    market: MarketResult
    suitability: Suitability
    risk: RiskResult
    exit: ExitResult | None
    messages: list[str]
    positive_factors: list[str]
    negative_factors: list[str]
    limitations: list[str]

    def to_markdown(self) -> str:
        score = self.suitability
        rating = "Unavailable" if score.normalised_score is None else f"{score.normalised_score:.1f}/100"
        if not score.complete:
            rating += " (incomplete assessment)"
        output = [
            f"# {self.ipo.name} — IPO analysis", "",
            f"Analysis time {self.as_of.astimezone(INDIA):%d %B %Y, %H:%M IST}. Strategy version `{self.strategy_version}`.",
            f"IPO status **{self.status}**. Fit **{score.classification}**. Score **{rating}**.",
            f"Weighted evidence coverage **{score.coverage_pct:.1f}%**. Risk **{self.risk.classification}**.",
            f"Assessed points **{score.available_points:.1f}/{score.assessed_weight:.1f}**. "
            f"Possible score bounds **{score.lower_bound:.1f}–{score.upper_bound:.1f}**.", "",
            "## Strategy factors", "",
        ]
        for factor in score.factors:
            value = "Unavailable" if factor.awarded is None else f"{factor.awarded:.2f}"
            output.append(f"- **{factor.label}** · {value}/{factor.maximum:g} · "
                          f"{factor.assessed_weight:g} assessed weight · {factor.status}. "
                          f"{factor.observed}. {factor.reason}")
            for source in factor.sources:
                output.append(f"  - {reference_text(source)}")
        for title, lines in (("Positive factors", self.positive_factors), ("Negative factors", self.negative_factors),
                             ("Information to verify", score.missing + self.messages)):
            output.extend(["", f"## {title}", "", *[f"- {line}" for line in lines]])
            if not lines:
                output.append("None recorded.")
        output.extend(["", "## Risk findings", ""])
        for item in self.risk.flags:
            output.append(f"- **{item.severity.capitalize()} · {item.name}**. {item.description} "
                          f"Evidence {item.evidence}. Verify: {item.verify}")
            output.extend(f"  - {reference_text(source)}" for source in item.sources)
        output.extend(["", "## Exit scenario", ""])
        if self.exit and self.gmp.price_basis:
            output.append(f"Entry uses {self.gmp.price_basis.label.lower()}. Target ₹{self.exit.target_price:,.2f} per share. "
                          f"Estimated net return {self.exit.net_return_pct:.2f}%. "
                          f"Holding deadline {self.exit.deadline or 'unavailable'}.")
        else:
            output.append("Exit target is unavailable until a price and lot size are supplied.")
        output.extend(["", "## Limitations", "", *[f"- {line}" for line in self.limitations], ""])
        return "\n".join(output)


def reference_text(ref: Reference) -> str:
    link = f"[{ref.name}]({ref.url})" if ref.url else ref.name
    items = [link]
    if ref.page:
        items.append(f"PDF page {ref.page}")
    if ref.observed_at:
        items.append(f"observed {ref.observed_at.astimezone(INDIA):%d %b %Y %H:%M IST}")
    if ref.snapshot_at:
        items.append(f"snapshot {ref.snapshot_at.astimezone(INDIA):%d %b %Y %H:%M IST}")
    items.append(f"retrieved {ref.retrieved_at.astimezone(INDIA):%d %b %Y %H:%M IST}")
    return " · ".join(items)


def ipo_identity(ipo: IPO) -> str:
    if ipo.slug:
        return f"catalog:{ipo.slug}"
    return "|".join(("local", " ".join(ipo.name.casefold().split()),
                     ipo.board or "", ipo.open_date.isoformat() if ipo.open_date else "",
                     (ipo.symbol or "").casefold()))


def ipo_at(ipo: IPO, as_of: datetime) -> IPO:
    facts = {key: source for key, source in ipo.sources.items() if Reference.from_source(source).known_at(as_of)}
    values = ipo.model_dump(include=facts.keys(), exclude_none=True)
    values.setdefault("name", "IPO identity unavailable at cutoff")
    return IPO.model_validate({**values, "slug": ipo.slug,
                               "sources": {key: source.model_dump() for key, source in facts.items()}})


class IPOAnalysisService:
    def __init__(self, catalog: Iterable[IPO], provider: DataAgent | None = None,
                 cross_check: bool = False, market_catalog: Iterable[IPO] | None = None):
        self.issues = {ipo_identity(ipo): ipo for ipo in catalog}
        self.market_catalog = list(market_catalog) if market_catalog is not None else list(self.issues.values())
        self.provider = provider
        self.cross_check = cross_check

    def analyse_ipo(self, ipo_id: str, strategy_config: StrategyConfig | None = None,
                    as_of: datetime | None = None, *, evidence: AnalysisInputs | None = None,
                    allotted_lots: int = 1, current_evidence: bool = False) -> IPOAnalysisReport:
        if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
            raise ValueError("The analysis cutoff must include a timezone")
        original = self.issues[ipo_id]
        config = strategy_config or default_strategy()
        inputs = evidence or AnalysisInputs()
        messages: list[str] = []

        def provider_result(label: str, fetch: Callable):
            try:
                result = fetch()
            except (sqlite3.Error, OSError, ProviderError, ValueError):
                logging.getLogger(__name__).exception("%s retrieval failed", label)
                messages.append(f"{label} is unavailable.")
                return None
            if result.message:
                messages.append(f"{label}: {result.message}")
            return result.data

        detail = snapshot = None
        if self.provider and original.slug:
            detail = provider_result(
                "Published subscription history", lambda: (
                    self.provider.detail(original.slug) if as_of is None
                    else self.provider.detail_at(original.slug, as_of)
                ),
            )
            board_source, symbol_source = (original.sources.get(key) for key in ("board", "symbol"))
            if (self.cross_check and original.symbol and original.board in {"Mainboard", "SME"}
                    and all(source and source.name == NAME for source in (board_source, symbol_source))):
                snapshot = provider_result(
                    "ipos.markets cross-check",
                    lambda: (
                        self.provider.subscription(original.symbol, original.board) if as_of is None
                        else self.provider.subscription_at(original.symbol, original.board, as_of)
                    ),
                )
        cutoff = as_of or utc_now()
        ipo = ipo_at(original, cutoff)
        observations = catalog_subscription(ipo)
        if detail:
            observations.extend(published_detail(detail))
        if snapshot:
            observations.extend(published_snapshot(ipo, snapshot))
        observations.extend(inputs.subscription)
        observations = [row for row in observations
                        if (not ipo.open_date or row.day >= ipo.open_date) and
                        (not ipo.close_date or row.day <= ipo.close_date)]
        gmp_history = list(inputs.gmp)
        if ipo.gmp_inr is not None and "gmp_inr" in ipo.sources:
            gmp_history.insert(0, GMPObservation(
                value_inr=float(ipo.gmp_inr), source=Reference.from_source(ipo.sources["gmp_inr"]),
            ))
        if ipo.listing_date:
            gmp_history = [row for row in gmp_history if row.source.observed_at is None or
                           row.source.observed_at.astimezone(INDIA).date() <= ipo.listing_date]
        basis = issue_price(ipo)

        def compute(label, fn, fallback):
            try:
                return fn()
            except (ValueError, ArithmeticError):
                logging.getLogger(__name__).exception("%s analysis failed", label)
                messages.append(f"{label} could not be calculated from the available inputs.")
                return fallback

        gmp = compute("GMP", lambda: analyse_gmp(gmp_history, basis, cutoff, config), GMPResult(price_basis=basis))
        demand = compute("Subscription", lambda: analyse_subscription(observations, cutoff, config), SubscriptionResult())
        financial = compute("Financials", lambda: analyse_financials(inputs.financials, cutoff, config), FinancialResult())
        valuation = compute("Valuation", lambda: analyse_valuation(
            financial, inputs.capital, inputs.peers, basis, cutoff, config,
        ), ValuationResult())
        market = compute("Market", lambda: analyse_market(
            inputs.market, self.market_catalog, cutoff, config, inputs.sector_index,
        ), MarketResult())
        score = score_ipo(config, gmp, demand, financial, valuation, market)
        risk = analyse_risk(ipo, cutoff, config, gmp, demand, financial, valuation, market,
                            score, inputs.disclosures, inputs.unreviewed_pdf and (as_of is None or current_evidence))
        exit_result = None
        if basis and ipo.lot_size_shares:
            exit_result = compute("Exit scenario", lambda: calculate_exit(ExitInputs(
                issue_price=basis.price, lot_size=ipo.lot_size_shares, allotted_lots=allotted_lots,
                listing_date=ipo.listing_date,
            ), config), None)
            if exit_result and gmp.implied_price is not None:
                gmp.gap_to_target = gmp.implied_price - float(exit_result.target_price)
        assessed = [item for item in score.factors if item.awarded is not None and item.maximum]
        positive = [f"{item.label} · {item.observed}" for item in assessed
                    if item.awarded >= .75 * item.assessed_weight]
        negative = [f"{item.label} · {item.observed}" for item in assessed
                    if item.awarded <= .30 * item.assessed_weight]
        return IPOAnalysisReport(
            ipo_id=ipo_id, ipo=ipo, as_of=cutoff, status=ipo.status(cutoff.astimezone(INDIA).date()),
            strategy_version=config.version, strategy=config, gmp=gmp, subscription=demand,
            financials=financial, valuation=valuation, market=market, suitability=score, risk=risk,
            exit=exit_result, messages=messages, positive_factors=positive, negative_factors=negative,
            limitations=[
                "Suitability uses preliminary heuristic rules. It is not a probability or a recommendation to apply.",
                "GMP is unofficial and can be unreliable. Subscription is demand evidence and cannot guarantee listing gains.",
                "Relative peer multiples do not establish fair value. A low risk label does not guarantee a profit.",
                "Exit prices and costs are scenario estimates. Execution, fees and actual taxes can differ.",
            ],
        )
