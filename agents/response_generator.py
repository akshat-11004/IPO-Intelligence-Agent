from datetime import date, timedelta
from ipaddress import ip_address
from urllib.parse import urlsplit

from pydantic import BaseModel

from agents.chat_schemas import AgentResponse, Chart, Intent, Table
from agents.ipo_analysis import IPOAnalysisReport, ipo_identity
from agents.tool_registry import CatalogResult, Ranking, TargetOutcome
from config.strategy import StrategyConfig
from data_sources.models import INDIA, IPO, Source
from services.demand import GMPResult, SubscriptionResult, issue_price
from services.exit_strategy import TradeResult
from services.fundamentals import FinancialResult, ValuationResult
from services.market import MarketResult
from services.risk import RiskResult
from services.scoring import Suitability


HELP = ("I can find open, upcoming or recently listed IPOs, compare issues, explain demand, valuation and risks, "
        "or calculate exit prices. Try “Which upcoming mainboard IPOs match my strategy?”")
FOLLOW_UP = {
    Intent.FULL_ANALYSIS: ["Why did it receive that score?", "What are its main risks?", "What if my profit target is 15%?"],
    Intent.RANK_IPOS: ["Compare the top three IPOs.", "Show upcoming mainboard IPOs."],
    Intent.COMPARE_IPOS: ["What are their main risks?", "Explain the first IPO's score."],
}
DEFAULT_FOLLOW_UP = ["Which IPOs are currently open?", "Show my investment strategy."]


def number(value, suffix="", prefix=""):
    return f"{prefix}{value:,.2f}{suffix}" if value is not None else "Unavailable"


def day(value):
    return value.isoformat() if value else "Unavailable"


def observation_time(source):
    if source and source.observed_at:
        return source.observed_at.astimezone(INDIA).strftime("%d %b %Y %H:%M IST")
    return "Publication time unavailable"


def status_line(score: Suitability):
    coverage = f"{score.coverage_pct:.1f}% coverage"
    if score.normalised_score is None:
        return f"{score.classification} · {coverage} · possible points {score.lower_bound:.1f}–{score.upper_bound:.1f}."
    state = "complete" if score.complete else "incomplete"
    return (f"{score.classification} · {score.normalised_score:.1f}/100 · {coverage} · {state} assessment. "
            f"Possible points {score.lower_bound:.1f}–{score.upper_bound:.1f}.")


def row(report: IPOAnalysisReport):
    last = report.financials.years[-1] if report.financials.years else None
    score = report.suitability
    demand = report.subscription.categories
    return {
        "IPO": report.ipo.name, "Fit": score.classification, "Assessment": "Complete" if score.complete else "Incomplete",
        "Suitability": round(score.normalised_score, 1) if score.normalised_score is not None else None,
        "Risk": report.risk.classification, "Coverage": f"{score.coverage_pct:.1f}%",
        "GMP": number(report.gmp.percent, "%"), "GMP status": report.gmp.status,
        "QIB": number(demand["qib"].value, "×") if "qib" in demand else "Unavailable",
        "NII": number(demand["nii"].value, "×") if "nii" in demand else "Unavailable",
        "Retail": number(demand["retail"].value, "×") if "retail" in demand else "Unavailable",
        "Revenue growth": number(last.revenue_growth if last else None, "%"),
        "PAT growth": number(last.pat_growth if last else None, "%"),
        "Valuation": report.valuation.classification, "Market": report.market.classification,
        "Verify": ", ".join(score.missing) or "All score factors covered",
    }


def overview(ipo: IPO, as_of):
    basis = issue_price(ipo)
    lots = ipo.minimum_application_lots or (1 if ipo.board == "Mainboard" else None)
    investment = ipo.lot_estimate_inr * lots if lots and ipo.lot_estimate_inr else None
    lot_label = " (one lot assumed)" if investment and not ipo.minimum_application_lots else ""
    return (f"{ipo.name} · {ipo.board or 'Board unavailable'} · {ipo.status(as_of.astimezone(INDIA).date())}. "
            f"{basis.label if basis else 'Issue price'} {number(basis.price if basis else None, prefix='₹')}. "
            f"Lot size {ipo.lot_size_shares or 'Unavailable'}. Minimum investment "
            f"{number(investment, prefix='₹')}{lot_label}. "
            f"Opens {day(ipo.open_date)}. Closes {day(ipo.close_date)}. Listing {day(ipo.listing_date)}.")


def add_chart(response, title, kind, x, **series):
    if x:
        response.charts.append(Chart(title=title, kind=kind, x=x, series=series))


def section(response: AgentResponse, value, label="") -> str:
    heading = f"{label} · " if label else ""
    if isinstance(value, GMPResult):
        add_chart(response, heading + "Unofficial GMP (₹)", "line",
                  [item.source.observed_at.astimezone(INDIA).date().isoformat() for item in value.history],
                  GMP=[item.value_inr for item in value.history])
        if value.status != "Available":
            response.missing_information.append(f"{heading}GMP evidence {value.status.lower()}")
        timing = f" Observed {observation_time(value.latest.source)}." if value.latest and value.latest.source.observed_at else ""
        return f"{heading}{value.explanation} Trend {value.trend.lower()}. Evidence {value.status.lower()}.{timing}"
    if isinstance(value, SubscriptionResult):
        rows = [{"Category": key.upper(), "Multiple": number(item.value, "×"), "Demand": item.band,
                 "Reporting": item.publication_status, "Evidence": item.status,
                 "Observation time": observation_time(item.source),
                 "Source": item.source.name if item.source else "Unavailable"} for key, item in value.categories.items()]
        if rows:
            response.tables.append(Table(title=heading + "Subscription", rows=rows))
        observed = {key.upper(): item.value for key, item in value.categories.items() if item.value is not None}
        add_chart(response, heading + "Subscription multiple", "bar", list(observed), Subscription=list(observed.values()))
        if not observed:
            response.missing_information.append(heading + "Subscription figures")
            return heading + "Subscription figures are unavailable."
        if not any(item.status == "Available" for item in value.categories.values()):
            return heading + "Fresh, usable subscription figures are unavailable. The table shows the last recorded readings."
        return heading + value.explanation
    if isinstance(value, FinancialResult):
        if not value.years:
            response.missing_information.append(heading + "Verified financial statements")
            return heading + "Verified financial statements are unavailable."
        latest = value.years[-1]
        add_chart(response, heading + "Financial performance (₹ crore)", "line",
                  [item.year.period_end.isoformat() for item in value.years],
                  Revenue=[item.amounts_cr["revenue"] for item in value.years],
                  PAT=[item.amounts_cr["pat"] for item in value.years])
        return (f"{heading}{value.basis} financials through {latest.year.period_end}. "
                f"Revenue growth {number(latest.revenue_growth, '%')}, PAT growth {number(latest.pat_growth, '%')}, "
                f"debt/equity {number(latest.debt_equity, '×')}, operating cash flow "
                f"{number(latest.amounts_cr['operating_cash_flow'], ' crore', '₹')}. "
                f"Financial check coverage {value.completeness:.0f}%."
                + (" Latest annual period is stale." if value.stale else ""))
    if isinstance(value, ValuationResult):
        return (f"{heading}{value.classification}. {value.explanation} "
                f"IPO P/E {number(value.pe, '×')}. Peer median P/E {number(value.peer_pe, '×')}.")
    if isinstance(value, MarketResult):
        if value.classification == "Insufficient data":
            response.missing_information.append(heading + "Current Nifty 50 closing observations")
        return (f"{heading}{value.classification}. {value.explanation} "
                f"Recent mainboard median listing gain {number(value.ipo_median_pct, '%')} "
                f"across {value.ipo_sample_size} reported issues. India VIX {number(value.vix)}.")
    if isinstance(value, Suitability):
        if value.factors:
            response.tables.append(Table(title=heading + "Score contributions", rows=[
                {"Factor": item.label, "Points": item.awarded, "Maximum": item.maximum,
                 "Assessed": item.assessed_weight, "Evidence": item.status, "Reason": item.reason}
                for item in value.factors
            ]))
        response.missing_information.extend(heading + item for item in value.missing)
        weak = sorted((item for item in value.factors if item.awarded is not None and item.assessed_weight),
                      key=lambda item: (item.awarded / item.assessed_weight, -item.assessed_weight))
        drivers = " Lowest assessed contributions include " + ", ".join(
            f"{item.label} ({item.awarded:.1f}/{item.assessed_weight:g})" for item in weak[:2]
        ) + "." if weak and weak[0].awarded < weak[0].assessed_weight else ""
        return heading + status_line(value) + drivers + " Suitability measures strategy fit. It does not predict returns."
    if isinstance(value, RiskResult):
        response.risk_warnings.extend(heading + f"{flag.severity.title()} · {flag.name}. {flag.evidence}"
                                      for flag in value.flags if flag.severity in {"moderate", "high", "critical"})
        if value.flags:
            response.tables.append(Table(title=heading + "Risk findings", rows=[
                {"Severity": flag.severity.title(), "Risk": flag.name, "Evidence": flag.evidence, "Verify": flag.verify}
                for flag in value.flags
            ]))
        names = ", ".join(flag.name for flag in value.flags[:3])
        return f"{heading}Overall risk {value.classification}." + (f" Key findings include {names}." if names else "")
    raise TypeError("Unsupported result section")


def full_report(response, report):
    lines = [overview(report.ipo, report.as_of)]
    for value in (report.gmp, report.subscription, report.financials, report.valuation,
                  report.market, report.suitability, report.risk):
        lines.append(section(response, value, report.ipo.name))
    if report.exit:
        exit = report.exit
        lines.append(f"One-lot exit scenario · target ₹{exit.target_price:,.2f}, "
                     f"gross profit ₹{exit.gross_profit:,.2f}, estimated net profit ₹{exit.net_profit:,.2f}, "
                     f"holding period {report.strategy.holding_days} calendar days. Deadline {day(exit.deadline)}."
                     + (f" Stop-loss ₹{exit.stop_loss_price:,.2f}." if exit.stop_loss_price is not None else ""))
    if report.positive_factors:
        lines.append("Positive factors include " + ", ".join(report.positive_factors) + ".")
    if report.negative_factors:
        lines.append("Weak factors include " + ", ".join(report.negative_factors) + ".")
    lines.append(f"Evidence assessed {report.as_of.astimezone(INDIA):%d %b %Y %H:%M IST}.")
    return "\n\n".join(lines)


def attribution(value):
    if isinstance(value, Source):
        yield value
    elif isinstance(value, BaseModel):
        for key in type(value).model_fields:
            if key not in {"strategy", "limitations"}:
                yield from attribution(getattr(value, key))
    elif isinstance(value, dict):
        for item in value.values():
            yield from attribution(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from attribution(item)


def safe_source(source: Source) -> Source:
    if source.url is None:
        return source
    parts = urlsplit(str(source.url))
    host = parts.hostname
    allowed = bool(parts.scheme in {"http", "https"} and not parts.username and not parts.password and host
                   and "." in host.strip(".") and not host.endswith((".local", ".localhost", ".internal")))
    if host:
        try:
            allowed = ip_address(host).is_global and parts.scheme in {"http", "https"} and not (
                parts.username or parts.password
            )
        except ValueError:
            pass
    return source if allowed else source.model_copy(update={"url": None})


def render_response(response, results, ctx):
    from agents.ml_tools import Forecast, HistoryReport, ModelReport, QualityReport
    from ml.config import TARGETS, UNAVAILABLE

    lines, sources = [], {}
    shown = [(step, results[step.id]) for step in response.plan if step.display and step.id in results]
    if response.classification.parameters.ml_ranked:
        shown.sort(key=lambda entry: -max(
            (item.value for item in entry[1].results if item.value is not None), default=float("-inf"),
        ) if isinstance(entry[1], Forecast) else 0)
    for step, value in shown:
        if isinstance(value, Forecast):
            for forecast in value.results:
                if forecast.status == "Unavailable":
                    lines.append(f"{value.company} · {forecast.definition}. {forecast.reason}")
                else:
                    estimate = forecast.value * 100 if forecast.unit == "probability" else forecast.value
                    times = forecast.decision_cutoff.astimezone(INDIA)
                    lines.append(
                        f"{value.company} · {forecast.definition}: {estimate:.1f}%. Evidence cutoff "
                        f"{times:%d %b %Y %H:%M IST}. Input coverage {forecast.coverage:.0%}. "
                        f"Model {forecast.model_version} · trained {forecast.trained_at.astimezone(INDIA):%d %b %Y} "
                        f"on {forecast.training_size} IPOs."
                    )
                    if forecast.validation:
                        response.tables.append(Table(title=f"{value.company} · chronological validation",
                                                     rows=[forecast.validation]))
                    if forecast.interval:
                        lines.append(f"Historical residual interval {forecast.interval[0]:.1f}% to {forecast.interval[1]:.1f}%.")
                    if forecast.supporting_features:
                        strongest = ", ".join(
                            f"{item['feature']} ({'higher' if item['change_vs_reference'] > 0 else 'lower'} estimate)"
                            for item in forecast.supporting_features[:3] if item["change_vs_reference"]
                        )
                        if strongest:
                            lines.append(f"Feature associations versus typical inputs include {strongest}.")
                response.risk_warnings.extend(forecast.warnings)
                response.missing_information.extend(forecast.missing)
            lines.append("Published model estimates use a fixed 10% hurdle. A price touch does not guarantee a fill. "
                         "The suitability score is a separate heuristic assessment.")
        elif isinstance(value, HistoryReport):
            if value.success_rate is None:
                lines.append(value.reason)
            else:
                lines.append(f"{value.hits} of {value.n} verified historical outcomes reached the target "
                             f"({value.success_rate:.1%}) through {value.as_of.astimezone(INDIA):%d %b %Y}."
                             + (f" Sector {value.sector}." if value.sector else ""))
                if value.reason:
                    lines.append(value.reason)
                lines.append("This describes the historical cohort.")
        elif isinstance(value, QualityReport):
            if value.quality:
                data = value.quality
                lines.append(f"Dataset {value.version} includes {data['included_ipo_records']} historical decisions "
                             f"from {data['cutoff_date_from']} through {data['cutoff_date_to']}. "
                             f"Verified price bars {data['bars']}.")
                response.tables.append(Table(title="Usable labelled records by target", rows=[
                    {"Target": TARGETS[key], "Usable records": count} for key, count in data["usable_by_target"].items()
                ]))
            else:
                lines.append("The historical dataset is unavailable.")
        elif isinstance(value, list) and value and isinstance(value[0], ModelReport):
            for model in value:
                if model.metadata:
                    data = model.metadata
                    lines.append(f"{TARGETS[model.target]} · {'production' if model.production else 'research only'}. "
                                 f"Version {data.get('version')}. Usable IPOs {data.get('usable_count', 'unavailable')}. "
                                 f"{data.get('reason') or ''}".strip())
                    if data.get("model_name"):
                        lines.append(f"{data['model_name']} trained on {data['training_size']} IPOs "
                                     f"on {data['trained_at'][:10]} UTC. Calibration {data['calibration']}.")
                    if data.get("test"):
                        response.tables.append(Table(title=f"{model.target} · final test", rows=[
                            {"Run": "Candidate", **data["test"]},
                            {"Run": "Historical baseline", **data.get("baseline_test", {})},
                        ]))
                else:
                    lines.append(f"{TARGETS[model.target]} · {UNAVAILABLE}")
        elif isinstance(value, IPOAnalysisReport):
            lines.append(full_report(response, value))
        elif isinstance(value, IPO):
            lines.append(overview(value, ctx.as_of))
        elif isinstance(value, CatalogResult):
            entries = value.records[:25]
            if entries and step.tool != "refresh_ipo_data":
                rows = []
                for ipo in entries:
                    term = ipo.sources.get("name")
                    rows.append({"IPO": ipo.name, "Board": ipo.board, "Opens": day(ipo.open_date),
                                 "Closes": day(ipo.close_date), "Lists": day(ipo.listing_date),
                                 "Freshness": term.freshness(ctx.as_of, timedelta(hours=24)) if term else "Unavailable"})
                response.tables.append(Table(title=step.tool.removeprefix("get_").replace("_", " ").capitalize(),
                                             rows=rows))
                lines.append(f"Found {len(value.records)} matching IPOs." + (" Showing the first 25." if len(value.records) > 25 else ""))
            elif step.tool == "refresh_ipo_data":
                lines.append(f"{len(value.records)} IPO records match your board preference after checking the catalog.")
            else:
                lines.append("No IPOs match the selected board and date window in the available catalog.")
            if value.message:
                response.errors.append(value.message)
            value = entries if step.tool != "refresh_ipo_data" else []
        elif isinstance(value, Ranking):
            lines.append(f"Screened {value.screened_count} of {value.eligible_count} eligible IPOs. "
                         f"{value.excluded_risk} exceeded the risk preference and "
                         f"{value.excluded_threshold} lacked verified readings at the selected thresholds. "
                         f"{value.unknown_risk} passed the filters with unknown risk.")
            for complete in (True, False):
                groups = {}
                for report in value.reports:
                    if report.suitability.complete == complete:
                        groups.setdefault(report.suitability.classification, []).append(row(report))
                for fit, rows in groups.items():
                    response.tables.append(Table(title=f"{fit} · {'complete' if complete else 'incomplete'}", rows=rows))
            for report in value.reports:
                if report.valuation.classification == "Significant valuation premium" and any(
                    item.band in {"Strong", "Very strong"} and item.status == "Available"
                    for item in report.subscription.categories.values()
                ):
                    response.risk_warnings.append(f"{report.ipo.name} has strong observed demand and a significant valuation premium.")
                factors = report.positive_factors[:2] + report.negative_factors[:1]
                summary = ". ".join(factors) if factors else "Evidence is limited"
                lines.append(f"{report.ipo.name} · {status_line(report.suitability)} {summary}. Risk {report.risk.classification.lower()}.")
        elif isinstance(value, list):
            if value:
                response.tables.append(Table(title="IPO comparison", rows=[row(item) for item in value]))
                lines.extend(f"{item.ipo.name} · {status_line(item.suitability)} Risk {item.risk.classification.lower()}. "
                             f"GMP {number(item.gmp.percent, '%')} ({item.gmp.status.lower()}). "
                             f"Valuation {item.valuation.classification.lower()}." for item in value)
                if len(value) == 1:
                    lines.append("Only one assessment was available for the requested comparison.")
            else:
                lines.append("No assessments were available for comparison.")
        elif isinstance(value, StrategyConfig):
            if step.tool == "update_strategy_config":
                response.updated_strategy = value
                lines.append("Updated your session strategy.")
            lines.append(f"Gross profit target {value.profit_target_pct:g}%. Maximum holding period {value.holding_days} calendar days. "
                         f"Preferred board {value.preferred_board}. Risk tolerance {value.risk_tolerance.lower()}. "
                         f"Minimum score coverage {value.minimum_coverage:g}%. Listing day is the preferred exit when the target is met.")
        elif isinstance(value, TradeResult):
            lines.append(f"Hypothetical sale at ₹{value.sale_price:,.2f} · gross profit per share "
                         f"₹{value.profit_per_share:,.2f} ({value.gross_return_pct:.2f}% gross return).")
            if value.quantity is not None:
                lines.append(f"For {value.quantity:,} shares, investment ₹{value.investment:,.2f}, gross profit "
                             f"₹{value.gross_profit:,.2f}, estimated net profit ₹{value.net_profit:,.2f} "
                             f"({value.net_return_pct:.2f}% net return). Estimated fees ₹{value.transaction_charges:,.2f} "
                             f"and tax ₹{value.tax:,.2f}.")
            else:
                lines.append("Provide the total number of shares for position totals and estimated net profit.")
        elif isinstance(value, TargetOutcome):
            closing = value.position
            if step.tool == "calculate_break_even_price" and closing:
                lines.append(f"Estimated break-even price ₹{closing.break_even_price:,.2f} per share for {closing.quantity:,} shares.")
            else:
                lines.append(f"Gross target ₹{value.target_per_share:,.2f} per share for a "
                             f"{value.strategy.profit_target_pct:g}% target, with a {value.strategy.holding_days}-calendar-day maximum.")
                if closing:
                    lines.append(f"{closing.quantity:,} shares · gross profit ₹{closing.gross_profit:,.2f}. "
                                 f"Estimated net profit ₹{closing.net_profit:,.2f}. Deadline {day(closing.deadline)}."
                                 + (f" Stop-loss ₹{closing.stop_loss_price:,.2f}." if closing.stop_loss_price else ""))
        elif isinstance(value, date):
            lines.append(f"The calendar holding deadline is {value.isoformat()}.")
        else:
            issue = ctx.analysis.issues.get(step.arguments.get("issue_id"))
            lines.append(section(response, value, issue.name if issue else ""))
            if isinstance(value, Suitability) and response.classification.parameters.profit_target_pct is not None:
                report = next((results.get(key) for key in step.dependencies if isinstance(results.get(key), IPOAnalysisReport)), None)
                if report and report.gmp.price_basis:
                    basis = report.gmp.price_basis
                    if report.exit:
                        lines.append(f"Your {report.strategy.profit_target_pct:g}% gross target corresponds to "
                                     f"₹{report.exit.target_price:,.2f} per share using the {basis.label.lower()}.")
                    else:
                        lines.append(f"The gross target is {report.strategy.profit_target_pct:g}%. The full exit "
                                     "scenario is unavailable until the lot size is known.")
        for source in attribution(value):
            ref = safe_source(source)
            sources.setdefault((ref.name, str(ref.url), ref.observed_at, ref.snapshot_at, ref.retrieved_at, ref.page), ref)
    calculators = (TradeResult, TargetOutcome, date)
    if any(isinstance(value, calculators) for _, value in shown):
        for key in response.classification.issue_ids:
            ipo = ctx.issue(key)
            basis = issue_price(ipo)
            refs = [basis.source] if basis and response.classification.parameters.issue_price is None else []
            for field in ("lot_size_shares", "listing_date"):
                if field in ipo.sources:
                    refs.append(ipo.sources[field])
            for source in refs:
                ref = safe_source(source)
                sources.setdefault((ref.name, str(ref.url), ref.observed_at, ref.snapshot_at, ref.retrieved_at, ref.page), ref)
    response.sources = list(sources.values())[:80]
    response.observation_times = sorted({ref.observed_at for ref in response.sources if ref.observed_at}, reverse=True)
    return lines
