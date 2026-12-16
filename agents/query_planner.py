from dataclasses import dataclass
from decimal import Decimal

from pydantic import ValidationError

from agents.chat_schemas import Classification, Intent, Parameters, Step, StrategyChange
from agents.ipo_analysis import ipo_identity
from agents.tool_executor import ExecutionLimits
from agents.tool_registry import ListArgs, ToolContext, list_issues
from services.demand import issue_price


LIST_TOOLS = {
    Intent.LIST_OPEN_IPOS: ("get_open_ipos", "Open"),
    Intent.LIST_UPCOMING_IPOS: ("get_upcoming_ipos", "Upcoming"),
    Intent.LIST_RECENT_IPOS: ("get_recently_listed_ipos", "Listed"),
}
SECTIONS = {
    Intent.GMP_ANALYSIS: "analyse_gmp",
    Intent.SUBSCRIPTION_ANALYSIS: "analyse_subscription",
    Intent.FINANCIAL_ANALYSIS: "analyse_financials",
    Intent.VALUATION_ANALYSIS: "analyse_valuation",
    Intent.MARKET_ANALYSIS: "analyse_market",
    Intent.RISK_ANALYSIS: "assess_risk",
    Intent.SUITABILITY_SCORE: "calculate_suitability_score",
    Intent.EXPLAIN_SCORE: "explain_suitability_score",
}
ISSUE_INTENTS = {Intent.IPO_DETAILS, Intent.FULL_ANALYSIS, *SECTIONS} - {Intent.MARKET_ANALYSIS}


@dataclass
class QueryPlan:
    steps: list[Step]
    notes: list[str]


def build_plan(classification: Classification, ctx: ToolContext, limits: ExecutionLimits) -> QueryPlan:
    params = classification.parameters
    ids = classification.issue_ids
    intents = classification.intents
    steps, notes = [], []
    issue_steps = {}
    board = params.board or ctx.strategy.preferred_board
    list_args = ListArgs(board=board, start=params.start, end=params.end)

    def step(tool, arguments=None, dependencies=(), display=True):
        node = Step(id=f"s{len(steps) + 1}", tool=tool, arguments=arguments or {},
                    dependencies=tuple(dependencies), display=display)
        steps.append(node)
        return node.id

    def analysis(key, *, display=False, published=False):
        if key in issue_steps:
            node = issue_steps[key]
            node.display |= display
            node.arguments["published"] |= published
            return node.id
        child = step("analyse_ipo", {"issue_id": key, "published": published}, display=display)
        issue_steps[key] = steps[-1]
        return child

    def shortlist(display=True):
        states = (params.timing,) if params.timing else ("Open", "Upcoming")
        candidates = []
        for status in states:
            candidates.extend(list_issues(ctx, list_args, status).records)
        candidates = list(dict.fromkeys(ipo_identity(ipo) for ipo in candidates))
        if not candidates:
            for tool, status in LIST_TOOLS.values():
                if status in states:
                    step(tool, list_args.model_dump())
            return None
        refs = [analysis(key, published=True) for key in candidates[:limits.candidates]]
        return step("rank_ipos", {
            "top": min(params.top or limits.candidates, 20), "eligible_count": len(candidates),
            "risk_tolerance": params.risk_tolerance or ctx.strategy.risk_tolerance,
            "min_gmp": params.min_gmp, "min_gmp_rupees": params.min_gmp_rupees,
            "min_subscription": params.min_subscription, "subscription_category": params.subscription_category,
        }, refs, display)

    if len(ids) > 5 or params.top is not None and not 1 <= params.top <= 20:
        return QueryPlan([], ["Use one to five named IPOs, or ask for a shortlist of up to 20."])
    if Intent.COMPARE_IPOS in intents and params.top is not None and params.top > 5:
        return QueryPlan([], ["Compare supports up to five IPOs. A shortlist can contain up to 20."])
    if params.start and params.end and params.start > params.end:
        return QueryPlan([], ["The end date must be on or after the start date."])
    if Intent.UPDATE_STRATEGY in intents:
        try:
            changes = strategy_change(params, keep_preferences=True).model_dump(exclude_none=True)
        except ValidationError:
            return QueryPlan([], ["Set a target from 0% to 100% and a holding period from 1 to 365 days."])
        if not changes:
            return QueryPlan([], ["What should change? You can set your profit target, holding period, risk tolerance or preferred board."])
        return QueryPlan([Step(id="s1", tool="update_strategy_config", arguments=changes)], [])

    compare_top = Intent.COMPARE_IPOS in intents and not ids and params.top is not None
    ranked = None
    for intent in intents:
        if intent is Intent.PREDICTION:
            tool = params.ml_tool or "predict_listing_gain"
            keys = ids
            if params.ml_ranked and not keys:
                eligible = list_issues(ctx, ListArgs(board="Mainboard", start=params.start, end=params.end),
                                       params.timing or "Upcoming").records
                keys = [ipo_identity(ipo) for ipo in eligible[:limits.candidates]]
                notes.append(f"Checked {len(keys)} of {len(eligible)} matching mainboard IPOs for validated predictions.")
            if not keys:
                from ml.config import UNAVAILABLE

                notes.append(UNAVAILABLE)
            for key in keys:
                step(tool, {"issue_id": key})
        elif intent in {Intent.MODEL_PERFORMANCE, Intent.DATASET_QUALITY, Intent.HISTORICAL_SUCCESS}:
            arguments = {"issue_id": ids[0]} if intent is Intent.HISTORICAL_SUCCESS and ids else {}
            if intent is Intent.HISTORICAL_SUCCESS and params.ml_tool == "predict_30_day_target":
                arguments["target"] = "thirty_day_classifier"
            step({Intent.MODEL_PERFORMANCE: "get_model_performance", Intent.DATASET_QUALITY: "get_dataset_quality_report",
                  Intent.HISTORICAL_SUCCESS: "get_historical_success_rate"}[intent]
                 if intent is not Intent.MODEL_PERFORMANCE or params.ml_tool != "get_model_metadata"
                 else "get_model_metadata", arguments)
        elif intent in LIST_TOOLS:
            step(LIST_TOOLS[intent][0], list_args.model_dump())
        elif intent is Intent.REFRESH_DATA:
            step("refresh_ipo_data", list_args.model_dump())
        elif intent is Intent.SHOW_STRATEGY:
            step("get_strategy_config")
        elif intent is Intent.RANK_IPOS and not compare_top:
            ranked = shortlist()
        elif intent is Intent.COMPARE_IPOS:
            if compare_top:
                ranked = ranked or shortlist(display=False)
                if ranked:
                    step("compare_ipos", {"top": params.top}, [ranked])
            else:
                step("compare_ipos", {"top": min(len(ids), 5)}, [analysis(key, published=True) for key in ids])
        elif intent is Intent.IPO_DETAILS:
            for key in ids:
                step("get_ipo_details", {"issue_id": key})
        elif intent is Intent.LIVE_PRICE:
            notes.append("Live traded share prices are unavailable from the app’s IPO data sources. "
                         + ("The figures above are published offer terms." if ids else ""))
            for key in ids:
                step("get_ipo_details", {"issue_id": key})
        elif intent is Intent.FULL_ANALYSIS:
            for key in classification.full_analysis_ids or ids:
                analysis(key, display=True, published=True)
        elif intent in SECTIONS:
            if intent is Intent.MARKET_ANALYSIS and not ids:
                step("analyse_market")
            for key in ids:
                child = analysis(key, published=intent in {
                    Intent.SUBSCRIPTION_ANALYSIS, Intent.RISK_ANALYSIS, Intent.SUITABILITY_SCORE, Intent.EXPLAIN_SCORE,
                })
                step(SECTIONS[intent], {"issue_id": key}, [child])
        elif intent in {Intent.EXIT_CALCULATOR, Intent.PROFIT_CALCULATOR}:
            calculator(step, notes, intent, params, [ctx.issue(key) for key in ids] or [None])
    return QueryPlan(steps, notes)


def strategy_change(params: Parameters, *, keep_preferences=False) -> StrategyChange:
    return StrategyChange(
        profit_target_pct=params.profit_target_pct, holding_days=params.holding_days,
        risk_tolerance=params.risk_tolerance if keep_preferences else None,
        preferred_board=params.board if keep_preferences else None,
    )


def calculator(step, notes, intent, params, issues):
    try:
        scenario = strategy_change(params)
    except ValidationError:
        notes.append("Use a target from 0% to 100% and a holding period from 1 to 365 days.")
        return
    if params.shares is not None and params.lots is not None:
        notes.append("Specify the total shares or the allotted lots so the position has one quantity.")
        return
    for ipo in issues:
        basis = issue_price(ipo) if ipo else None
        entry = params.issue_price if params.issue_price is not None else Decimal(str(basis.price)) if basis else None
        listed = params.listing_date or (ipo.listing_date if ipo else None)
        quantity = params.shares
        if params.lots is not None:
            if not ipo or ipo.lot_size_shares is None:
                notes.append("Provide the total shares, or name an IPO with a known lot size.")
                continue
            quantity = ipo.lot_size_shares * params.lots
        label = f"{ipo.name}. " if ipo else ""
        entry_label = ("User-entered issue price" if params.issue_price is not None
                       else basis.label if basis else None)
        if params.deadline:
            if listed:
                step("calculate_holding_deadline", {"listing_date": listed, "scenario": scenario.model_dump()})
            else:
                notes.append(label + "Provide the listing date to calculate the holding deadline.")
            if intent is Intent.EXIT_CALCULATOR and not params.break_even:
                continue
        if entry is None:
            notes.append(label + "Provide an issue price or name an IPO with a published price.")
            continue
        if intent is Intent.PROFIT_CALCULATOR:
            if params.sale_price is None:
                notes.append(label + "Provide a sale price to estimate profit or net return.")
                continue
            tool = "calculate_net_return" if params.net_return else "calculate_profit"
            step(tool, {"issue_price": entry, "sale_price": params.sale_price, "quantity": quantity})
        else:
            if params.break_even and quantity is None:
                notes.append(label + "Provide the total shares to calculate a break-even price with position-level fees.")
                continue
            if quantity is None and ipo and ipo.lot_size_shares is not None:
                quantity = ipo.lot_size_shares
                notes.append(label + "The position estimate assumes one lot.")
            tool = "calculate_break_even_price" if params.break_even else "calculate_target_price"
            step(tool, {"issue_price": entry, "listing_date": listed, "quantity": quantity,
                        "scenario": scenario.model_dump()})
        notes.append(f"{label}Entry basis · {entry_label}.")


def timing_filter(query: str, params: Parameters):
    from agents.intent_classifier import normalise
    import re

    q = normalise(query)
    if re.search(r"\b(?:open and upcoming|upcoming and open)\b", q):
        return params
    if re.search(r"\b(?:upcoming|next week|coming next)\b", q):
        return params.model_copy(update={"timing": "Upcoming"})
    if re.search(r"\b(?:open|currently bidding)\b", q):
        return params.model_copy(update={"timing": "Open"})
    return params
