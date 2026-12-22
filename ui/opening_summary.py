"""Plain-language presentation of the existing historical range and lot calculations."""

from datetime import timedelta
from html import escape

import streamlit as st

from agents.opening_agent import stamp
from agents.opening_chat import rupees, when
from data_sources.models import INDIA, utc_now


def compact(amount):
    return rupees(amount).removesuffix(".00")


def outcome(amount):
    if not amount:
        return "Break even"
    return f"{compact(abs(amount))} {'gain' if amount > 0 else 'loss'}"


def range_description(r, minimum):
    prices = r.display.prices
    if not r.price:
        reason = "No issue price or upper price band is available."
        if not r.ipo.lot_size_shares:
            reason += " Lot size is also missing."
        return "Waiting for pricing details", reason
    if not prices:
        count = len(r.comparison.peers)
        return "Too few past listings", (
            f"Insufficient comparable IPO data. Found {count} of the {minimum} matches needed. "
            "You can still try your own opening price."
        )
    low, _, high = prices
    if low < r.price < high:
        title = "The range includes both gains and losses"
    elif high < r.price:
        title = "The middle range shows a loss"
    elif low > r.price:
        title = "The middle range shows a gain"
    elif low == high:
        title = "The middle range shows break-even"
    elif low == r.price:
        title = "Break-even to a gain before charges"
    else:
        title = "A loss to break-even before charges"
    return title, (
        "Some matches rely on share price alone. The businesses may differ."
        if "price-only" in r.comparison.basis
        else "Based on past listings with similar offer characteristics."
    )


def financial_description(r):
    years = r.financial.years
    if not years:
        return (
            "Awaiting verified accounts",
            "We need three years of annual revenue and profit to assess this business.",
        )
    if r.financial.stale:
        return "Accounts need updating", "The latest verified year is too old for a current assessment."
    if len(years) < 3:
        return "Partial financial history", f"We have {len(years)} of the three full years needed."
    if r.rating == "Insufficient information":
        return (
            "Gaps in the accounts",
            "We need profit and comparable revenue figures for three consecutive years.",
        )
    return r.rating, " ".join(r.notes) or "Check the annual figures and risks below."


def insight(title, description, notice=False):
    return (
        f'<div class="insight{" notice" if notice else ""}"><b>{escape(title)}</b>{escape(description)}</div>'
    )


def identity_header(r):
    ipo = r.ipo
    today = r.now.astimezone(INDIA).date()
    status = ipo.status(today)
    if ipo.open_date and ipo.close_date:
        dates = f"{ipo.open_date:%d %b} – {ipo.close_date:%d %b %Y}"
    else:
        dates = "Bidding dates incomplete"
    if ipo.close_date == today and status == "Open":
        status = "Closes today"
    tone = "open" if status == "Open" else "pending" if status == "Closes today" else ""
    initials = "".join(word[0] for word in ipo.name.split()[:2]).upper()
    minimum = r.position(ipo.minimum_application_lots or 1)
    label = "Final issue price" if ipo.issue_price_inr else "Upper band assumed" if r.price else "Offer price"
    cost = compact(minimum.investment) if minimum else "Needs lot size" if r.price else "Pending"
    return f"""
<div class="issuer"><div class="monogram" aria-hidden="true">{escape(initials)}</div>
<div class="title"><h3>{escape(ipo.name)}</h3><small>{dates}</small></div>
<span class="badge {tone}">{status}</span></div>
<div class="terms"><div><small>{label}</small><b>{compact(r.price) if r.price else "Pending"}</b></div>
<div><small>Minimum investment</small><b>{cost}</b></div></div>"""


def provenance(r):
    sources = r.ipo.sources
    source = sources.get("issue_price_inr") or sources.get("price_band_max_inr") or sources["name"]
    timestamp = stamp(source)
    stale = r.now - timestamp > timedelta(hours=24)
    text = "Older snapshot" if stale else "Snapshot" if source.snapshot_at else "Recorded"
    count = f"{len(r.comparison.peers)} past IPOs" if r.price else "Comparison pending"
    if r.projection:
        count = "Market ML"
    return (
        f'<div class="footnote"><span>{count}</span>'
        f'<span class="{"old" if stale else ""}">{text} · {when(timestamp)}</span></div>'
    )


def scenarios(r, lots):
    pos = r.position(lots)
    result = f'<div class="scenario labels"><small>Scenario</small><small>Per share</small><small>For {lots} lot{"s" if lots != 1 else ""}</small></div>'
    for label, price in zip(("Lower", "Middle", "Upper"), r.display.prices):
        amount = pos.pnl(price) if pos else None
        tone = "loss" if amount and amount < 0 else "gain" if amount else ""
        result += (
            f'<div class="scenario {"mid" if label == "Middle" else ""}"><span>{label}</span>'
            f'<span>{compact(price)}</span><span class="{tone}">'
            f"{outcome(amount) if pos else 'Lot size missing'}</span></div>"
        )
    return result


def gross_range(r, minimum, lots):
    """Show the total opening outcome across all allotted shares."""
    if not r.display.prices:
        title, reason = range_description(r, minimum)
        return insight(title, reason, notice=True)
    position = r.position(lots)
    if not position:
        return insight(
            "Gross range unavailable",
            "Shares per lot are missing. You can still check the opening prices per share.",
            notice=True,
        )

    low, median, high = (position.pnl(price) for price in r.display.prices)
    quantity = f"{lots:,} allotted lot{'s' if lots != 1 else ''} &middot; {position.shares * lots:,} shares"

    def endpoint(amount):
        tone = "gain" if amount > 0 else "loss" if amount < 0 else ""
        return f'<strong class="{tone}">{outcome(amount)}</strong>'

    bounds = endpoint(low)
    if low != high:
        bounds += f" <span>to</span> {endpoint(high)}"
    note = "Some matches use share price alone." if "price-only" in r.display.basis else ""
    if r.projection:
        note = escape(r.projection.basis)
    return (
        '<div class="insight gross-range">'
        "<b>Estimated gross profit or loss at listing</b>"
        f"<div>{quantity}</div>"
        f'<div class="gross-bounds">{bounds}</div>'
        f"<div>Median &middot; {outcome(median)}</div>"
        f"{'<small>' + note + '</small>' if note else ''}</div>"
    )


def card(r, minimum, exact):
    html = identity_header(r) + gross_range(r, minimum, 1)
    if exact and r.display.prices:
        html += scenarios(r, 1)
    st.markdown(html + provenance(r), unsafe_allow_html=True)


def dashboard(records, report, minimum, navigate, details_page):
    st.header("Open and upcoming IPOs")
    st.caption(
        "Estimates assume you sell one allotted lot at the listing open, before fees and taxes. The range uses lower and upper quartiles. Actual gains or losses can fall outside this range."
    )
    if not records:
        st.info("No open or upcoming IPOs found. You can add an IPO below to try your own scenario.")
        return
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        group = (
            st.segmented_control(
                "Filter IPOs", ["All", "Open", "Upcoming"], default="All", label_visibility="collapsed"
            )
            or "All"
        )
        exact = st.toggle(
            "Show opening prices and lot outcomes",
            help="Compare three opening scenarios for one allotted lot, before taxes and charges.",
        )
    if exact:
        st.caption("The middle row shows the median opening scenario.")

    today = utc_now().astimezone(INDIA).date()
    keys = [k for k, x in records.items() if group == "All" or x.status(today) == group]
    if not keys:
        st.info("No IPOs match this filter. Choose All to see the other offers.")
    for start in range(0, len(keys), 2):
        for col, key in zip(st.columns(2), keys[start : start + 2]):
            r = report(key)
            if r is None:
                continue
            with col, st.container(key="offer_" + key):
                card(r, minimum, exact)
                if r.warnings:
                    st.warning(" · ".join(r.warnings))
                st.button(
                    "View details",
                    icon=":material/arrow_forward:",
                    icon_position="right",
                    width="stretch",
                    key="view" + key,
                    on_click=navigate,
                    args=(details_page, key),
                )
