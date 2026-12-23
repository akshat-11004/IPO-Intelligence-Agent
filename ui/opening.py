import re

import streamlit as st

from agents.loss_agent import probability, study
from agents.opening_agent import daily_stage, stamp
from agents.opening_chat import ask, rupees, when
from ml.issuer_features import ISSUER, report_features
from ui.opening_inputs import evidence_inputs
from ui.opening_summary import (
    financial_description,
    gross_range,
    identity_header,
    provenance,
    range_description,
    scenarios,
)

DASH, DETAILS, CHAT = "IPO Dashboard", "IPO Details", "AI Assistant"
MISSING = "Unavailable"


def navigate(page, key):
    st.session_state.page = page
    st.session_state.selected = key
    st.session_state.pop("picker", None)
    st.session_state.pop("context", None)


def number(value, suffix=""):
    return f"{value:,.2f}{suffix}" if value is not None else MISSING


def day(value):
    return value.strftime("%d %b %Y") if value else MISSING


def valuation(r):
    st.write(f"Offer P/E  **{number(r.pe, '×')}**   ·   Peer median P/E  **{number(r.peer_pe, '×')}**")
    st.caption(
        "P/E divides the offer price by the latest verified annual earnings per share. It is unavailable if earnings are zero or negative."
    )
    if r.pe and r.peer_pe:
        st.write(f"Difference from peer median {(r.pe / r.peer_pe - 1):+.1%}.")
    else:
        st.caption("A positive annual EPS and recent dated industry peers are needed for a comparison.")

    if r.peers:
        st.caption("Listed companies used for the peer comparison")
        st.dataframe(
            [
                {
                    "Company": p.company,
                    "P/E": number(p.pe),
                    "Price date": day(p.source.observed_at),
                    "Source": p.source.name,
                    "PDF page": p.source.page,
                }
                for p in r.peers
            ],
            hide_index=True,
        )


def demand(r):
    st.caption(
        "QIB means qualified institutional buyers. NII means non-institutional investors. A multiple of 1× means bids equal the shares offered in that category."
    )
    items = r.demand.categories
    for key, item in items.items():
        if item.value is None:
            st.write(key.upper() + " · Unavailable")
            continue
        st.write(f"**{key.upper()}  {item.value:g}×** · {daily_stage(r.ipo, item)} · {item.status}")
        st.caption(
            f"{item.source.name} · {when(stamp(item.source))} · Change from first day {number(item.growth_pct, '%')}"
        )
    qib, retail = items["qib"], items["retail"]
    if qib.value is not None and qib.status in ("Available", "Provisional"):
        st.write(f"Institutional bidding looks {qib.band.lower()} at this observation.")
        if (
            retail.value is not None
            and retail.status in ("Available", "Provisional")
            and retail.daily[-1].day == qib.daily[-1].day
        ):
            relation = (
                "above" if qib.value > retail.value else "below" if qib.value < retail.value else "equal to"
            )
            st.write(f"The institutional multiple is {relation} the retail multiple.")
    st.caption("Early demand may change. Closing-day readings can still be provisional.")


def details(key, r, evidence, desk, client):
    with st.container(key="breakdown"):
        st.markdown(identity_header(r), unsafe_allow_html=True)
        lots = int(st.number_input("Allotted lots", min_value=1, max_value=100000, value=1, key="lots" + key))
        position = r.position(lots)
        if position:
            st.write(f"**{rupees(position.investment)} invested** across {position.shares * lots:,} shares")
        st.markdown(gross_range(r, desk.rules.minimum, lots) + provenance(r), unsafe_allow_html=True)
        if r.display.prices:
            st.markdown(scenarios(r, lots), unsafe_allow_html=True)
            st.caption(
                "Assumes all allotted shares are sold at the listing open, before fees and taxes. The middle row shows the estimated median. Losses can exceed the lower scenario."
            )
        else:
            st.caption("Use the calculator below to explore a price of your choice.")
        st.button(
            "Ask about this IPO", on_click=navigate, args=(CHAT, key), icon=":material/chat_bubble_outline:"
        )
    for warning in r.warnings:
        st.warning(warning)
    with st.container(key="calculator"):
        st.subheader("Try a different opening price")
        c1, c2 = st.columns(2)
        price = (
            float(r.price)
            if r.price
            else c1.number_input("Assumed issue price (₹)", min_value=0.01, value=None, key="cost" + key)
        )
        shares = r.ipo.lot_size_shares or c2.number_input(
            "Shares per lot", min_value=1, value=None, key="qty" + key
        )
        guess = st.number_input(
            "Hypothetical opening price (₹)", min_value=0.0, value=None, step=1.0, key="guess" + key
        )
        if guess is not None and price and shares:
            from services.opening import Position

            example = Position(price=price, shares=shares, lots=lots)
            st.metric("Hypothetical gross profit or loss", rupees(example.pnl(guess)))
            st.caption(
                f"Investment {rupees(example.investment)} · {guess / price - 1:+.2%} before charges and taxes."
            )

    x = r.ipo
    st.subheader("What to check")
    results = study()
    if results:
        with st.expander("Loss risk and data coverage"):
            inputs = report_features(r)
            available = sum(k in inputs for k in ISSUER)
            st.write(f"{available} of {len(ISSUER)} company and news indicators available")
            chance = probability(r, results)
            if chance is None:
                st.caption(
                    "No validated loss probability available for this offer. The lower end of the range is not a loss limit."
                )
            else:
                st.metric("Estimated probability of opening below issue price", f"{chance:.0%}")
            for risk in r.risks:
                st.write(risk)
    with st.expander("How the range works"):
        if r.display.returns:
            lo, mid, hi = r.display.returns
            st.write(f"Return range **{lo:+.1%} to {hi:+.1%}**, with a median of {mid:+.1%}.")
        st.write(r.display.basis)
        if r.projection:
            st.write(
                "The model estimates the 25th, 50th and 75th percentiles of opening returns under similar market conditions. All IPOs share these market inputs. Each offer uses its own price and lot size."
            )
        else:
            st.write(
                f"We look back {desk.rules.months} months and require at least {desk.rules.minimum} peers. "
                "We apply the 25th, middle and 75th percentile opening returns to the issue price. "
                "This shows the middle half of past outcomes. It does not guarantee a price."
            )
        st.write(
            f"Listing date · {day(x.listing_date)}   |   Sector · {x.sector or MISSING}   |   Industry · {x.industry or MISSING}"
        )
        st.write(f"Price band · {rupees(x.price_band_min_inr)} to {rupees(x.price_band_max_inr)}")
        st.write(
            f"Offer size · {number(x.issue_size_cr)}   |   Fresh issue · {number(x.fresh_issue_cr)}   |   Offer for sale · {number(x.ofs_cr)} (₹ crore)"
        )
    title, reason = financial_description(r)
    if r.filing and r.filing.board == "Mainboard":
        st.caption(
            f"Mainboard confirmed in the SEBI prospectus. Retrieved {when(r.filing.source.retrieved_at)}."
        )
        if r.filing.sections or r.filing.company_id:
            with st.expander("About the company"):
                if r.filing.company_id:
                    st.text(f"Corporate identification number   {r.filing.company_id}")
                st.caption("Read the company disclosures in the original prospectus.")
                for name, page in r.filing.sections.items():
                    st.markdown(f"[{name} (PDF page {page})]({r.filing.source.url}#page={page})")
        if r.filing.pages:
            st.markdown(
                " / ".join(
                    f"[{name} (p. {page})]({r.filing.source.url}#page={page})"
                    for name, page in r.filing.pages.items()
                )
            )
    with st.expander("Financial performance - " + title):
        st.write(reason)
        if r.financial.years:
            rows = []
            for y in r.financial.years:
                rows.append(
                    {
                        "Year ended": str(y.year.period_end),
                        "Source": y.year.source.name,
                        "Revenue": number(y.amounts_cr["revenue"]),
                        "Net profit": number(y.amounts_cr["pat"]),
                        "Revenue growth": number(y.revenue_growth, "%"),
                        "Profit growth": number(y.pat_growth, "%"),
                        "Net margin": number(y.net_margin, "%"),
                        "Operating cash flow": number(y.amounts_cr["operating_cash_flow"]),
                        "Debt / equity": number(y.debt_equity),
                        "ROE": number(y.roe, "%"),
                        "EPS (₹)": number(y.year.eps_inr),
                    }
                )
            st.caption(f"{r.financial.basis} · amounts in ₹ crore except EPS")
            st.dataframe(rows, hide_index=True)
            missing = [k for k, v in rows[-1].items() if v == MISSING]
            if missing:
                st.caption("Unavailable for the latest year · " + ", ".join(missing))
        else:
            st.info(
                "Verified annual revenue, profit, cash flow, equity, debt and EPS are unavailable. Add checked figures from a filing below."
            )
        if r.summary and r.summary.financial:
            st.caption("Public filing summary · reporting period unconfirmed, excluded from annual trends")
            for name, value in r.summary.financial.items():
                st.write(name.replace("fin_", "").replace("_", " ").upper(), number(value))
    qib = r.demand.categories["qib"]
    demand_label = (
        "No verified reading"
        if qib.value is None
        else qib.band + " bidding"
        if qib.status in ("Available", "Provisional")
        else qib.status
    )
    with st.expander("Institutional demand - " + demand_label):
        demand(r)
    with st.expander("Anchor investors"):
        if r.summary and r.summary.anchor_cr is not None:
            st.write("Reported anchor allocation · ₹" + number(r.summary.anchor_cr) + " crore")
        if r.anchor:
            for k, v in r.anchor.items():
                st.write(f"{k} · {v}")
        else:
            st.write(
                "Investor names, participation and concentration are unavailable. Add a checked allocation below."
            )
        st.caption("Institutional participation cannot guarantee a positive opening.")
    with st.expander("Valuation"):
        valuation(r)
    with st.expander("Historical comparisons"):
        if r.comparison.peers:
            st.dataframe(
                [
                    {
                        "Company": p.name,
                        "Listed": str(p.listed),
                        "Issue (₹)": float(p.price),
                        "Open (₹)": float(p.opening),
                        "Return": f"{p.gain:+.2%}",
                        "Source": p.source,
                        "Retrieved": when(p.retrieved),
                    }
                    for p in r.comparison.peers
                ],
                hide_index=True,
            )
        else:
            st.info(range_description(r, desk.rules.minimum)[1])
    with st.expander("Major risks"):
        for risk in [v for v in r.risks if not v.startswith("Insufficient comparable")] + [
            "Demand can change and the listing can open below the price you paid."
        ]:
            st.write("• " + risk)
    with st.expander("Data sources"):
        for label, url in r.documents.items():
            st.link_button(label.replace("_", " ").upper(), str(url))
        sources = (
            list(x.sources.values())
            + [y.year.source for y in r.financial.years]
            + [p.source for p in r.peers + evidence.allocations]
            + [i.source for i in r.demand.history]
        )
        for s in {s.model_dump_json(): s for s in sources}.values():
            st.text(
                f"{s.name} · {when(stamp(s))} · retrieved {when(s.retrieved_at)}"
                + (f" · page {s.page}" if s.page else "")
            )
            if s.url:
                st.text(str(s.url))
    evidence_inputs(key, evidence, client)


def assistant(records, report, client):
    st.header("Ask about an IPO")
    st.caption(
        "Choose a company or type its name. Ask about a range, two lots, demand, risks or a comparison."
    )
    keys = [None, *records]
    chosen = st.session_state.get("selected")

    def label(k):
        return records[k].name if k else "No selection"

    first = st.selectbox(
        "IPO context (optional)",
        keys,
        index=keys.index(chosen) if chosen in keys else 0,
        format_func=label,
        key="context",
    )
    second = (
        st.selectbox("Compare with (optional)", [k for k in keys if k != first or not k], format_func=label)
        if first
        else None
    )
    turns = st.session_state.setdefault("turns", [])
    if not client.configured:
        st.caption(
            "Local calculations are available. Set GROQ_API_KEY on the server for general conversation."
        )
    if st.button("Clear chat"):
        turns.clear()
    for q, a, _ in turns:
        st.chat_message("user").text(q)
        st.chat_message("assistant").text(a.text)
        if a.warning:
            st.warning(a.warning)
    if query := st.chat_input("What if I receive two lots?", max_chars=750):
        query = client.redact(query)
        mentions = [
            k
            for k, x in records.items()
            if any(
                re.search(r"\b" + re.escape(n) + r"\b", query, re.IGNORECASE) for n in (x.name, x.symbol) if n
            )
        ]
        context = mentions or [k for k in (first, second) if k] or (turns[-1][2] if turns else [])
        if len(mentions) == 1 and first and first != mentions[0] and "compar" in query.lower():
            context = [first, *mentions]
        with st.spinner("Checking company data and filings..."):
            reports = [report(k) for k in context[:2] if k in records]
        history = [(q, a.text) for q, a, _ in turns if not a.topic and not a.warning]
        answer = ask(query, reports, client, history, turns[-1][1] if turns else None)
        turns.append((query, answer, context))
        del turns[:-12]
        st.rerun()
