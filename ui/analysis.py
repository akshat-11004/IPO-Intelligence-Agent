from decimal import Decimal

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from agents.ipo_analysis import IPOAnalysisReport, IPOAnalysisService, ipo_identity, reference_text
from config.strategy import StrategyConfig
from data_sources.analysis_models import CATEGORIES, AnalysisInputs
from data_sources.models import INDIA, IPO, utc_now
from services.exit_strategy import ExitInputs, calculate_exit
from ui.analysis_demo import demo_inputs, demo_listing_sample
from ui.analysis_inputs import input_panel, session_evidence
from ui.chat_navigation import open_chat
from ui.dashboard import UNAVAILABLE, local_time
from ui.strategy_settings import archive, strategy


def number(value, unit="", prefix=""):
    return f"{prefix}{value:,.2f}{unit}" if value is not None else UNAVAILABLE


def plot(figure: go.Figure, y_label: str):
    figure.update_layout(
        height=260, margin=dict(l=8, r=8, t=12, b=8), yaxis_title=y_label,
        legend=dict(orientation="h", yanchor="bottom", y=1.0),
    )
    figure.update_yaxes(automargin=True)
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})


def reports_for(records, agent, cross_check, public_catalog, is_demo):
    return IPOAnalysisService(
        records, agent, cross_check=cross_check,
        market_catalog=demo_listing_sample() if is_demo else public_catalog,
    )


def evidence_for(ipo: IPO, is_demo: bool) -> AnalysisInputs:
    return demo_inputs(ipo) if is_demo else session_evidence(ipo_identity(ipo))


def display_label(ipo: IPO) -> str:
    return f"{ipo.name} · {ipo.board or 'Board unavailable'} · {ipo.open_date or 'Open date unavailable'}"


def analysis_page(records, agent, cross_check, public_catalog, is_demo):
    st.header("IPO analysis")
    if not records:
        st.info("Choose public data or add an IPO on the dashboard.")
        return
    service = reports_for(records, agent, cross_check, public_catalog, is_demo)
    ids = list(service.issues)
    preferred = st.session_state.pop("analysis_requested", None)
    if preferred in service.issues:
        st.session_state["analysis_issue"] = preferred
    selected = st.selectbox("IPO to analyse", ids, key="analysis_issue",
                            format_func=lambda entity: display_label(service.issues[entity]))
    ipo = service.issues[selected]
    explain, risks = st.columns(2)
    explain.button("Explain this score", on_click=open_chat, args=("Explain this IPO’s score.", (selected,)))
    risks.button("Summarise risks", on_click=open_chat, args=("What are the main risks?", (selected,)))
    if not is_demo:
        input_panel(selected)
    config = strategy()
    report_key = "current_demo_analysis" if is_demo else "current_analysis"
    scope = f"demo:{selected}" if is_demo else selected
    if st.button("Generate analysis", type="primary"):
        with st.spinner("Analysing available evidence…"):
            report = service.analyse_ipo(selected, config, evidence=evidence_for(ipo, is_demo))
        st.session_state[report_key] = report
        now = utc_now()
        archive().add("report", scope, report, report.as_of, now)
        archive().add("risk", scope, report.risk, report.as_of, now)
    report = st.session_state.get(report_key)
    if report is None or report.ipo_id != selected:
        render_ipo_overview(ipo)
        st.caption("Generate a report to see suitability, evidence coverage and risk.")
        render_exit(ipo, config, selected)
    else:
        if report.strategy_version != config.version:
            st.info("Settings have changed since this report. Generate a new analysis to apply them.")
        render_report(report)
        render_exit(report.ipo, config, selected)
    from ui.ml_pages import ipo_predictions

    ipo_predictions(ipo, agent, cross_check, public_catalog, is_demo)


def render_ipo_overview(ipo: IPO, report: IPOAnalysisReport | None = None):
    from services.demand import issue_price

    st.subheader(ipo.name)
    basis = report.gmp.price_basis if report else issue_price(ipo)
    minimum_lots = ipo.minimum_application_lots or (1 if ipo.board == "Mainboard" else None)
    minimum_investment = ipo.lot_estimate_inr * minimum_lots if ipo.lot_estimate_inr and minimum_lots else None
    data = [
        ("IPO status", report.status if report else ipo.status(utc_now().astimezone(INDIA).date())),
        (basis.label if basis else "Issue price", number(basis.price if basis else None, prefix="₹")),
        ("Shares per lot", ipo.lot_size_shares), ("One-lot estimate", number(ipo.lot_estimate_inr, prefix="₹")),
        ("Estimated minimum investment", number(minimum_investment, prefix="₹")),
        ("Opening date", ipo.open_date), ("Closing date", ipo.close_date), ("Listing date", ipo.listing_date),
    ]
    st.dataframe(pd.DataFrame([{"Offer term": label, "Value": str(value) if value is not None else UNAVAILABLE}
                               for label, value in data]), hide_index=True, width="stretch")
    if basis:
        st.caption(reference_text(basis.source))
    if minimum_investment is not None and ipo.minimum_application_lots is None:
        st.caption("The mainboard minimum estimate assumes one application lot. Verify the offer terms.")
    if ipo.rhp_url:
        st.link_button("Open the red herring prospectus", str(ipo.rhp_url))


def render_report(report: IPOAnalysisReport):
    render_ipo_overview(report.ipo, report)
    st.caption(f"Analysed {local_time(report.as_of)} · Strategy {report.strategy_version}")
    for message in report.messages:
        st.warning(message)
    score = report.suitability
    gmp = report.gmp
    a, b, c = st.columns(3)
    a.metric("Suitability out of 100", number(score.normalised_score), border=True)
    b.metric("Weighted evidence coverage", number(score.coverage_pct, "%"), border=True)
    c.metric("Overall risk", report.risk.classification, border=True)
    completeness = "Complete assessment" if score.complete else "Incomplete assessment"
    st.write(f"**{score.classification}** · {completeness}. Possible score range "
             f"{score.lower_bound:.1f}–{score.upper_bound:.1f}.")
    a, b, c = st.columns(3)
    a.metric("Unofficial GMP", number(gmp.percent, "%"))
    b.metric("Implied listing price", number(gmp.implied_price, prefix="₹"))
    c.metric("Gross target per share", number(report.exit.target_price if report.exit else None, prefix="₹"))
    tabs = st.tabs(["GMP", "Subscription", "Financials", "Valuation", "Market", "Scores and risks", "Report"])
    with tabs[0]:
        gmp_section(report)
    with tabs[1]:
        subscription_section(report)
    with tabs[2]:
        financial_section(report)
    with tabs[3]:
        valuation_section(report)
    with tabs[4]:
        market_section(report)
    with tabs[5]:
        score_and_risk_section(report)
    with tabs[6]:
        summary_section(report)


def gmp_section(report):
    gmp = report.gmp
    st.subheader("Unofficial GMP")
    st.write(gmp.explanation)
    st.caption(f"Evidence status {gmp.status}. Unofficial GMP is unregulated and can be unreliable.")
    if gmp.latest:
        st.caption(reference_text(gmp.latest.source))
    if gmp.history:
        dates = [row.source.observed_at.astimezone(INDIA).date() for row in gmp.history]
        premiums = [row.value_inr for row in gmp.history]
        plot(go.Figure(go.Scatter(x=dates, y=premiums, mode="lines+markers")), "GMP (₹)")
        if gmp.price_basis:
            percentages = [value / gmp.price_basis.price * 100 for value in premiums]
            plot(go.Figure(go.Scatter(x=dates, y=percentages, mode="lines+markers")), "GMP (%)")
    facts = [
        ("Trend", gmp.trend), ("Latest GMP", number(gmp.latest.value_inr if gmp.latest else None, prefix="₹")),
        ("Implied listing price", number(gmp.implied_price, prefix="₹")),
        *((f"{days}-day average", number(gmp.averages_inr.get(days), prefix="₹")) for days in (3, 5, 7)),
        ("7-day minimum", number(gmp.minimum_inr, prefix="₹")), ("7-day maximum", number(gmp.maximum_inr, prefix="₹")),
        ("7-day volatility", number(gmp.volatility_inr, prefix="₹")),
        ("7-day percentage-point change", number(gmp.change_pp, " pp")),
        ("Implied price minus target", number(gmp.gap_to_target, prefix="₹")),
    ]
    show_facts(facts)


def subscription_section(report):
    st.subheader("Subscription demand")
    result = report.subscription
    st.write(result.explanation)
    rows, bars, daily = [], [], []
    for key in CATEGORIES:
        category = result.categories.get(key)
        if not category:
            continue
        label = key if key in {"retail", "overall"} else key.upper()
        if category.value is not None:
            bars.append({"Category": label.capitalize() if key in {"retail", "overall"} else label,
                         "Subscription (×)": category.value})
        rows.append({
            "Category": label, "Latest": number(category.value, "×"), "Demand": category.band,
            "Publication status": category.publication_status, "Evidence": category.status,
            "Growth": number(category.growth_pct, "%"), "Acceleration": number(category.acceleration, "×"),
        })
        daily.extend({
            "Day": entry.day, "Category": label, "Subscribed": number(entry.multiple, "×"),
            "Change": number(entry.change, "×"), "Growth": number(entry.growth_pct, "%"),
        } for entry in category.daily)
        if category.source:
            st.caption(f"{label} · {reference_text(category.source)}")
    if bars:
        plot(go.Figure(go.Bar(
            x=[row["Category"] for row in bars], y=[row["Subscription (×)"] for row in bars],
        )), "Subscription (×)")
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if daily:
        st.markdown("**Daily subscription changes**")
        st.dataframe(pd.DataFrame(daily), hide_index=True, width="stretch")
    st.caption("High subscription cannot guarantee a listing gain.")


def financial_section(report):
    result = report.financials
    st.subheader("Financial performance")
    st.caption(f"{result.basis or 'Accounting basis unavailable'} · Financial check coverage {result.completeness:.0f}%")
    if not result.years:
        st.info("No verified annual financial statements are available.")
        return
    chart = pd.DataFrame([{"Year ended": item.year.period_end, "Revenue (₹ crore)": item.amounts_cr["revenue"],
                           "PAT (₹ crore)": item.amounts_cr["pat"]} for item in result.years]).set_index("Year ended")
    columns = [name for name in chart.columns if chart[name].notna().any()]
    if columns:
        plot(go.Figure([
            go.Scatter(x=list(chart.index), y=chart[column].tolist(), name=column, mode="lines+markers")
            for column in columns
        ]), "₹ crore")
    show_facts([
        ("Revenue CAGR", number(result.revenue_cagr, "%")),
        ("PAT CAGR", number(result.pat_cagr, "%")),
    ])
    st.dataframe(pd.DataFrame([{
        "Year ended": item.year.period_end, "Revenue": number(item.amounts_cr["revenue"]),
        "PAT": number(item.amounts_cr["pat"]), "OCF": number(item.amounts_cr["operating_cash_flow"]),
        "Debt": number(item.amounts_cr["debt"]), "Assets": number(item.amounts_cr["assets"]),
        "Liabilities": number(item.amounts_cr["liabilities"]), "EPS (₹)": number(item.year.eps_inr),
        "Revenue growth": number(item.revenue_growth, "%"), "PAT growth": number(item.pat_growth, "%"),
        "EBITDA margin": number(item.ebitda_margin, "%"), "Net margin": number(item.net_margin, "%"),
        "Debt/equity": number(item.debt_equity, "×"), "ROE": number(item.roe, "%"), "ROCE": number(item.roce, "%"),
    } for item in result.years]), hide_index=True, width="stretch")
    st.caption("Financial amounts in ₹ crore, except EPS. ROE and ROCE use consecutive-year average balances.")
    for item in result.years:
        st.caption(f"Year ended {item.year.period_end} · {reference_text(item.year.source)}")
    if result.stale:
        st.warning("The most recent annual period is stale.")
    bullet_section("Financial strengths", result.strengths)
    bullet_section("Financial weaknesses", result.weaknesses)
    bullet_section("Financial data gaps", result.unknown)


def valuation_section(report):
    result = report.valuation
    st.subheader("Peer valuation")
    st.write(result.explanation)
    show_facts([
        ("Classification", result.classification), ("IPO P/E", number(result.pe, "×")),
        ("IPO P/B", number(result.pb, "×")), ("Market capitalisation", number(result.market_cap_cr, " crore", "₹")),
        ("EV / EBITDA", number(result.ev_ebitda, "×")), ("Peer median P/E", number(result.peer_pe, "×")),
        ("Peer median P/B", number(result.peer_pb, "×")), ("P/E premium", number(result.pe_premium, "%")),
        ("P/B premium", number(result.pb_premium, "%")), ("Post-issue EPS", number(result.eps, prefix="₹")),
        ("EPS basis", result.eps_basis or UNAVAILABLE),
    ])
    if result.peers:
        st.dataframe(pd.DataFrame([{
            "Peer": peer.company, "P/E": number(peer.pe, "×"), "P/B": number(peer.pb, "×"),
            "Source": peer.source.name, "Observed": local_time(peer.source.observed_at),
        } for peer in result.peers]), hide_index=True, width="stretch")
    for ref in dict.fromkeys(reference_text(ref) for ref in result.sources + [peer.source for peer in result.peers]):
        st.caption(ref)


def market_section(report):
    market = report.market
    st.subheader("Market conditions")
    st.write(f"**{market.classification}** · {market.explanation}")
    show_facts([
        *((f"Nifty {size}-session return", number(market.returns_pct.get(size), "%")) for size in (5, 20, 60)),
        *((f"Nifty {size}-session moving average", number(market.moving_averages.get(size))) for size in (20, 50)),
        ("Nifty 20-session annualised volatility", number(market.volatility_pct, "%")),
        (f"Sector return · {market.sector_index or UNAVAILABLE}", number(market.sector_return_pct, "%")
         + (" (stale)" if market.sector_stale else "")),
        ("India VIX", number(market.vix) + (" (stale)" if market.vix_stale else "")),
        ("Recent mainboard IPOs in sample", str(market.ipo_sample_size)),
        ("Recent median listing gain", number(market.ipo_median_pct, "%")),
        ("Recent IPOs with at least 10% gain", number(market.ipo_at_least_10_pct, "%")),
    ])
    for name, ref in (("Nifty 50", market.source), ("Sector", market.sector_source), ("India VIX", market.vix_source)):
        if ref:
            st.caption(f"{name} · {reference_text(ref)}")
    recent = {ref.name for ref in market.ipo_sources}
    if recent:
        st.caption(f"Recent listing sample source · {', '.join(sorted(recent))}")
        if "The IPO List (theipolist.in)" in recent:
            st.link_button("Listing data and methodology", "https://theipolist.in/ipo-data")


def score_and_risk_section(report):
    score = report.suitability
    st.subheader("Suitability breakdown")
    st.caption(f"Assessed points {score.available_points:.2f} out of {score.assessed_weight:g} assessed weight.")
    st.dataframe(pd.DataFrame([{
        "Factor": item.label, "Observed": item.observed, "Points": number(item.awarded), "Maximum": item.maximum,
        "Assessed weight": round(item.assessed_weight, 2), "Reason": item.reason,
        "Evidence": item.status, "Observed at": local_time(item.observed_at),
        "Source": ", ".join(dict.fromkeys(ref.name for ref in item.sources)) or UNAVAILABLE,
    } for item in score.factors]), hide_index=True, width="stretch")
    bullet_section("Missing or excluded factors", score.missing)
    st.subheader(f"Risk · {report.risk.classification}")
    st.caption("Risk is assessed independently of suitability. Low risk cannot guarantee a profit.")
    for risk in report.risk.flags:
        st.markdown(f"**{risk.severity.capitalize()} · {risk.name}**")
        st.text(f"{risk.description} Evidence: {risk.evidence}. Verify: {risk.verify}")
        for ref in risk.sources[:5]:
            st.caption(reference_text(ref))
    if not report.risk.flags:
        st.info("No specific risk flags were triggered by the assessed evidence.")


def summary_section(report):
    st.subheader("Analysis summary")
    st.write(f"{report.ipo.name} · **{report.suitability.classification}**")
    bullet_section("Positive factors", report.positive_factors)
    bullet_section("Negative factors", report.negative_factors)
    bullet_section("Material risks", [risk.name for risk in report.risk.flags
                                    if risk.severity in ("moderate", "high", "critical")])
    bullet_section("Verify before using the analysis", report.suitability.missing + report.messages)
    if report.exit:
        st.write(f"Gross target **₹{report.exit.target_price:,.2f} per share**.")
    for line in report.limitations:
        st.caption(line)
    left, right = st.columns(2)
    left.download_button("Download report Markdown", report.to_markdown(), "ipo-analysis.md", "text/markdown")
    right.download_button("Download report JSON", report.model_dump_json(indent=2), "ipo-analysis.json", "application/json")


def show_facts(facts):
    st.dataframe(pd.DataFrame([{"Metric": label, "Value": value} for label, value in facts]),
                 hide_index=True, width="stretch")


def bullet_section(title, lines):
    if lines:
        st.markdown(f"**{title}**")
        for line in lines:
            st.write(f"• {line}")


def render_exit(ipo: IPO, config: StrategyConfig, entity: str):
    from services.demand import issue_price

    basis = issue_price(ipo)
    st.subheader("Exit strategy calculator")
    st.caption(f"Entry basis {basis.label.lower() if basis else 'hypothetical price'}. "
               "Targets are scenario prices and may not execute.")
    with st.form(f"exit:{entity}:{config.version}"):
        a, b, c = st.columns(3)
        cost = a.number_input("Scenario issue price (₹)", min_value=0.0, value=basis.price if basis else 0.0)
        lot_size = b.number_input("Shares per lot", min_value=0, value=ipo.lot_size_shares or 0)
        lots = c.number_input("Allotted lots", min_value=1, value=1)
        budget = a.number_input("Investment budget (₹, optional)", min_value=0.0, value=0.0)
        gross = b.number_input("Gross profit target (%)", 0.0, 100.0, config.profit_target_pct)
        hold = c.number_input("Maximum holding days", 1, 365, config.holding_days)
        enable = a.checkbox("Use stop-loss", config.stop_loss_pct is not None)
        stop = b.number_input("Scenario stop-loss (%)", .01, 99.99, config.stop_loss_pct or 5.0)
        desired = c.number_input("Desired net return (%)", 0.0, 100.0, config.desired_net_return_pct)
        submitted = st.form_submit_button("Calculate exit")
    if cost <= 0 or lot_size <= 0:
        if submitted:
            st.warning("Enter a positive share price and lot size.")
        return
    scenario = config.model_copy(update={"profit_target_pct": gross, "holding_days": hold,
                                        "stop_loss_pct": stop if enable else None, "desired_net_return_pct": desired})
    try:
        result = calculate_exit(ExitInputs(issue_price=Decimal(str(cost)), lot_size=lot_size, allotted_lots=lots,
                                          listing_date=ipo.listing_date), scenario)
    except (ValueError, ArithmeticError):
        st.error("The scenario could not be calculated. Review its price, lot size and holding period.")
        return
    show_facts([
        ("Total investment", number(result.investment, prefix="₹")),
        ("Gross target per share", number(result.target_price, prefix="₹")),
        ("Gross profit at target", number(result.gross_profit, prefix="₹")),
        ("Estimated transaction charges", number(result.target_transaction_charges, prefix="₹")),
        ("Estimated tax", number(result.target_tax, prefix="₹")),
        ("Estimated net profit", number(result.net_profit, prefix="₹")),
        ("Estimated net return", number(result.net_return_pct, "%")),
        ("Price required for desired net return", number(result.net_target_price, prefix="₹")),
        ("Break-even price", number(result.break_even_price, prefix="₹")),
        ("Stop-loss price", number(result.stop_loss_price, prefix="₹") if enable else "Disabled"),
        ("Maximum planned loss at stop fill", number(result.maximum_planned_loss, prefix="₹") if enable else "Disabled"),
        ("Holding deadline", str(result.deadline) if result.deadline else UNAVAILABLE),
    ])
    if budget and Decimal(str(budget)) < result.investment:
        st.warning("The allotted lots exceed the entered investment budget.")
    st.caption(f"Assumptions · ₹{config.fixed_charges_inr:,.2f} fixed charges, {config.sell_fee_pct:g}% selling fee, "
               f"{config.tax_pct:g}% tax on positive profit after charges. Holding deadline uses calendar days.")


def compare_page(records, agent, cross_check, public_catalog, is_demo):
    st.header("Compare IPOs")
    if not records:
        st.info("Choose public data or add IPOs on the dashboard.")
        return
    service = reports_for(records, agent, cross_check, public_catalog, is_demo)
    selected = st.multiselect("Select up to five IPOs", list(service.issues), max_selections=5,
                              format_func=lambda entity: display_label(service.issues[entity]))
    st.button("Explain comparison", on_click=open_chat, args=("Compare these IPOs.", tuple(selected)),
              disabled=len(selected) < 2)
    refresh = st.checkbox("Fetch current subscription details", value=False) if agent else False
    current = strategy()
    if st.button("Compare selected IPOs", type="primary", disabled=not selected):
        with st.spinner("Building your comparison…"):
            reports = [
                service.analyse_ipo(entity, current, as_of=None if refresh or is_demo else utc_now(),
                                    evidence=evidence_for(service.issues[entity], is_demo))
                for entity in selected
            ]
        st.session_state.comparison = (tuple(selected), current.version, is_demo, reports)
    saved = st.session_state.get("comparison")
    if not saved or saved[:3] != (tuple(selected), current.version, is_demo):
        return
    reports = list(saved[3])
    order = st.selectbox("Sort by", ["Suitability", "Risk", "GMP"])
    if order == "Suitability":
        reports.sort(key=lambda item: (not item.suitability.complete, item.suitability.normalised_score is None,
                                       -(item.suitability.normalised_score or 0)))
    elif order == "Risk":
        risk = {"High": 0, "Moderate": 1, "Low": 2, "Unknown": 3}
        reports.sort(key=lambda item: risk[item.risk.classification])
    else:
        reports.sort(key=lambda item: (item.gmp.status != "Available", item.gmp.percent is None, -(item.gmp.percent or 0)))
    rows = []
    for report in reports:
        annual = report.financials.years[-1] if report.financials.years else None
        categories = report.subscription.categories
        stale = [item.label for item in report.suitability.factors if item.status == "Stale"]
        rows.append({
            "IPO": report.ipo.name, "Board": report.ipo.board or UNAVAILABLE,
            "Assessment": "Complete" if report.suitability.complete else "Incomplete",
            "Weighted coverage": number(report.suitability.coverage_pct, "%"),
            "Suitability": number(report.suitability.normalised_score), "Fit": report.suitability.classification,
            "Risk": report.risk.classification, "GMP": number(report.gmp.percent, "%"), "GMP trend": report.gmp.trend,
            "GMP evidence": report.gmp.status,
            **{label: number(categories[key].value, "×") if key in categories else UNAVAILABLE
               for key, label in (("qib", "QIB"), ("nii", "NII"), ("retail", "Retail"))},
            "Revenue growth": number(annual.revenue_growth if annual else None, "%"),
            "PAT growth": number(annual.pat_growth if annual else None, "%"),
            "Valuation": report.valuation.classification, "Market": report.market.classification,
            "Stale factors": ", ".join(stale) or "None flagged",
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("Suitability sort puts complete assessments first. Compare coverage and risk before interpreting scores.")
    if any(report.messages for report in reports):
        for report in reports:
            if report.messages:
                st.warning(f"{report.ipo.name} · {' '.join(report.messages)}")
