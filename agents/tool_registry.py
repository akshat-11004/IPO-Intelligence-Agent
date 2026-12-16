from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from agents.chat_schemas import BoardPreference, Count, Inputs, Price, RiskTolerance, StrategyChange
from agents.data_agent import DataAgent
from agents.ipo_analysis import IPOAnalysisReport, IPOAnalysisService, ipo_at, ipo_identity
from config.strategy import StrategyConfig
from data_sources.analysis_models import AnalysisInputs
from data_sources.models import INDIA, IPO
from services.demand import GMPResult, SubscriptionResult
from services.exit_strategy import ExitInputs, ExitResult, TradeResult, calculate_exit, calculate_trade, holding_deadline
from services.fundamentals import FinancialResult, ValuationResult
from services.market import MarketResult, analyse_market
from services.risk import RiskResult
from services.scoring import Suitability


class ToolError(Exception):
    """A tool error whose message is safe to display."""


class ListArgs(Inputs):
    board: BoardPreference = "Mainboard"
    start: date | None = None
    end: date | None = None


class IssueArgs(Inputs):
    issue_id: Annotated[str, Field(min_length=1, max_length=350)]


class AnalysisArgs(IssueArgs):
    published: bool = False


class SearchArgs(Inputs):
    query: Annotated[str, Field(min_length=1, max_length=250)]


class ComparisonArgs(Inputs):
    top: Annotated[int, Field(ge=1, le=5)] = 5


class RankArgs(Inputs):
    top: Annotated[int, Field(ge=1, le=20)] = 8
    eligible_count: Annotated[int, Field(ge=0)]
    risk_tolerance: RiskTolerance = "Moderate"
    min_gmp: Annotated[Decimal, Field(ge=-100, le=100_000)] | None = None
    min_gmp_rupees: Annotated[Decimal, Field(ge=-10_000_000, le=10_000_000)] | None = None
    min_subscription: Annotated[Decimal, Field(ge=0, le=100_000)] | None = None
    subscription_category: Literal["qib", "nii", "retail", "overall"] = "overall"


class TradeArgs(Inputs):
    issue_price: Price
    sale_price: Price
    quantity: Count | None = None


class TargetArgs(Inputs):
    issue_price: Price
    quantity: Count | None = None
    listing_date: date | None = None
    scenario: StrategyChange = Field(default_factory=StrategyChange)


class DeadlineArgs(Inputs):
    listing_date: date
    scenario: StrategyChange = Field(default_factory=StrategyChange)


class MarketArgs(Inputs):
    issue_id: str | None = None


class TargetOutcome(BaseModel):
    target_per_share: Decimal
    position: ExitResult | None = None
    price: Decimal
    strategy: StrategyConfig


class CatalogResult(BaseModel):
    records: list[IPO]
    message: str | None = None


class Ranking(BaseModel):
    reports: list[IPOAnalysisReport]
    screened_count: int
    eligible_count: int
    excluded_risk: int
    excluded_threshold: int
    unknown_risk: int


@dataclass(frozen=True)
class ToolContext:
    analysis: IPOAnalysisService
    strategy: StrategyConfig
    as_of: datetime
    evidence: dict[str, AnalysisInputs]
    provider: DataAgent | None
    catalog_message: str | None = None
    prediction_models: dict | None = None
    historical_dataset: BaseModel | None = None

    def issue(self, issue_id):
        ipo = self.analysis.issues.get(issue_id)
        if ipo is None:
            raise ToolError("The IPO is unavailable in this data mode.")
        return ipo_at(ipo, self.as_of)

    def inputs(self, issue_id):
        return self.evidence.get(issue_id or "", self.evidence.get("", AnalysisInputs()))


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    output: TypeAdapter
    run: Callable
    timeout: float
    accepts_partial: bool = False
    error: str = "This tool could not complete."

    @property
    def required(self) -> list[str]:
        return [key for key, field in self.input_model.model_fields.items() if field.is_required()]

    @property
    def optional(self) -> list[str]:
        return [key for key in self.input_model.model_fields if key not in self.required]

    def execute(self, context, arguments, dependencies):
        inputs = self.input_model.model_validate(arguments)
        return self.output.validate_python(self.run(context, inputs, dependencies))


def list_issues(ctx: ToolContext, args: ListArgs, status: str) -> CatalogResult:
    if args.start and args.end and args.end < args.start:
        raise ToolError("The end date must be on or after the start date.")
    today = ctx.as_of.astimezone(INDIA).date()
    board = {"Mainboard", "SME"} if args.board == "Mainboard and SME" else {args.board}
    date_field = {"Open": "close_date", "Upcoming": "open_date", "Listed": "listing_date"}[status]
    start = args.start or (today - timedelta(days=30) if status == "Listed" and not args.end else date.min)
    end = args.end or date.max
    items = []
    for original in ctx.analysis.issues.values():
        if original.board not in board:
            continue
        ipo = ipo_at(original, ctx.as_of)
        relevant = getattr(ipo, date_field)
        if ipo.board in board and ipo.status(today) == status and relevant and start <= relevant <= end:
            items.append(ipo)
    return CatalogResult(records=sorted(items, key=lambda ipo: (getattr(ipo, date_field), ipo.name),
                                       reverse=status == "Listed"), message=ctx.catalog_message)


def search(ctx, args, _):
    from agents.entity_extractor import find_issues

    ids, ambiguous = find_issues(args.query, ctx.analysis.issues)
    return CatalogResult(records=[ctx.issue(key) for key in (ids or ambiguous)[:10]],
                         message="Several IPOs match." if ambiguous else ctx.catalog_message)


def refresh(ctx, args, _):
    if ctx.provider is None:
        raise ToolError("Public refresh is unavailable in this data mode.")
    result = ctx.provider.catalog(force=True)
    if result.data is None:
        raise ToolError("The public IPO catalog could not be refreshed.")
    records = [ipo for ipo in result.data.records
               if args.board == "Mainboard and SME" and ipo.board in {"Mainboard", "SME"} or ipo.board == args.board]
    return CatalogResult(records=records, message=result.message)


def report(ctx, args, _):
    live = args.published and ctx.provider is not None
    return ctx.analysis.analyse_ipo(args.issue_id, ctx.strategy, None if live else ctx.as_of,
                                    evidence=ctx.inputs(args.issue_id), current_evidence=True)


def project(attribute):
    def run(ctx, args, results):
        return getattr(results[0] if results else report(ctx, AnalysisArgs(issue_id=args.issue_id), ()), attribute)
    return run


def market(ctx, args, results):
    if args.issue_id is not None:
        return project("market")(ctx, args, results)
    inputs = ctx.inputs(None)
    return analyse_market(inputs.market, ctx.analysis.market_catalog, ctx.as_of, ctx.strategy)


def target(ctx, args, _):
    config = args.scenario.apply(ctx.strategy)
    solution = calculate_exit(ExitInputs(issue_price=args.issue_price, lot_size=args.quantity or 1,
                                         listing_date=args.listing_date), config)
    return TargetOutcome(target_per_share=solution.target_price, price=args.issue_price, strategy=config,
                         position=solution if args.quantity is not None else None)


RISK_ORDER = {"Low": 0, "Moderate": 1, "High": 2}


def ranking_key(report):
    score = report.suitability
    return (not score.complete, score.normalised_score is None,
            -(score.normalised_score if score.normalised_score is not None else 0), report.ipo.name)


def rank(ctx, args, results):
    excluded_risk = excluded_threshold = unknown_risk = 0
    chosen = []
    for item in results:
        if (item.gmp.status != "Available" and (args.min_gmp is not None or args.min_gmp_rupees is not None)
                or args.min_gmp is not None and (item.gmp.percent is None or item.gmp.percent < args.min_gmp)
                or args.min_gmp_rupees is not None and (item.gmp.latest is None
                   or item.gmp.latest.value_inr < args.min_gmp_rupees)):
            excluded_threshold += 1
            continue
        reading = item.subscription.categories.get(args.subscription_category)
        if args.min_subscription is not None and (
            reading is None or reading.status != "Available" or reading.value is None or reading.value < args.min_subscription
        ):
            excluded_threshold += 1
            continue
        level = RISK_ORDER.get(item.risk.classification)
        if level is not None and level > RISK_ORDER[args.risk_tolerance]:
            excluded_risk += 1
            continue
        unknown_risk += level is None
        chosen.append(item)
    return Ranking(reports=sorted(chosen, key=ranking_key)[:args.top], screened_count=len(results),
                   eligible_count=args.eligible_count, excluded_risk=excluded_risk,
                   excluded_threshold=excluded_threshold, unknown_risk=unknown_risk)


def compare(ctx, args, results):
    if results and isinstance(results[0], Ranking):
        return results[0].reports[:args.top]
    return list(results)[:args.top]


def create_registry() -> dict[str, ToolSpec]:
    from agents.ml_tools import register_ml_tools

    registry = {}

    def add(name, description, inputs, output, fn, *, timeout=2, accepts_partial=False):
        registry[name] = ToolSpec(name, description, inputs, TypeAdapter(output), fn, timeout, accepts_partial)

    for name, label, status in (
        ("get_open_ipos", "Retrieve open IPOs", "Open"),
        ("get_upcoming_ipos", "Retrieve upcoming IPOs", "Upcoming"),
        ("get_recently_listed_ipos", "Retrieve recently listed IPOs", "Listed"),
    ):
        add(name, label, ListArgs, CatalogResult, lambda ctx, args, deps, state=status: list_issues(ctx, args, state))
    add("search_ipo", "Search the current IPO catalog", SearchArgs, CatalogResult, search)
    add("get_ipo_details", "Retrieve an IPO record", IssueArgs, IPO, lambda ctx, args, _: ctx.issue(args.issue_id))
    add("refresh_ipo_data", "Refresh the public catalog", ListArgs, CatalogResult, refresh, timeout=12)
    add("analyse_ipo", "Analyse available IPO evidence", AnalysisArgs, IPOAnalysisReport, report, timeout=14)
    for name, description, field, output in (
        ("get_gmp_history", "Retrieve dated unofficial GMP", "gmp", GMPResult),
        ("analyse_gmp", "Analyse unofficial GMP", "gmp", GMPResult),
        ("get_subscription_data", "Retrieve subscription data", "subscription", SubscriptionResult),
        ("analyse_subscription", "Analyse investor demand", "subscription", SubscriptionResult),
        ("analyse_financials", "Assess verified financials", "financials", FinancialResult),
        ("analyse_valuation", "Compare valuation with peers", "valuation", ValuationResult),
        ("assess_risk", "Assess risks and coverage", "risk", RiskResult),
        ("calculate_suitability_score", "Calculate strategy fit", "suitability", Suitability),
        ("explain_suitability_score", "Explain assessed points and missing factors", "suitability", Suitability),
    ):
        add(name, description, IssueArgs, output, project(field))
    add("analyse_market", "Analyse available market data", MarketArgs, MarketResult, market)
    add("compare_ipos", "Compare IPO evidence", ComparisonArgs, list[IPOAnalysisReport], compare, accepts_partial=True)
    add("rank_ipos", "Build a research shortlist", RankArgs, Ranking, rank, accepts_partial=True)
    add("calculate_target_price", "Calculate an exit price scenario", TargetArgs, TargetOutcome, target)
    for name in ("calculate_profit", "calculate_net_return"):
        add(name, "Calculate proceeds using the configured fees and taxes", TradeArgs, TradeResult,
            lambda ctx, args, _: calculate_trade(args.issue_price, args.sale_price, args.quantity, ctx.strategy))
    add("calculate_break_even_price", "Calculate the break-even price", TargetArgs, TargetOutcome, target)
    add("calculate_holding_deadline", "Calculate the calendar holding deadline", DeadlineArgs, date,
        lambda ctx, args, _: holding_deadline(args.listing_date, args.scenario.apply(ctx.strategy)))
    add("get_strategy_config", "Read the session strategy", Inputs, StrategyConfig, lambda ctx, args, _: ctx.strategy)
    add("update_strategy_config", "Validate a requested strategy update", StrategyChange, StrategyConfig,
        lambda ctx, args, _: args.apply(ctx.strategy))
    register_ml_tools(add)
    return registry
