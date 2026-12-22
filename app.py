import os
import sqlite3
from datetime import timedelta
from pathlib import Path

import streamlit as st

from agents.data_agent import DataAgent, merge_records
from agents.groq_client import GroqClient
from agents.opening_agent import Desk, Evidence
from agents.opening_filings import ExcludedOffer
from config.settings import (
    cache_path,
    public_enabled,
    refresh_minutes,
    subscription_enabled,
)
from data_sources.models import utc_now
from database.repository import PublicCache
from services.opening import Rules
from ui.market import market_panel
from ui.opening import CHAT, DASH, DETAILS, assistant, details, navigate, when
from ui.opening_inputs import private_entries
from ui.opening_summary import dashboard


@st.cache_resource
def get_agent(path, minutes):
    return DataAgent(PublicCache(path), minutes)


def main():
    st.set_page_config(page_title="IPO Explorer", page_icon="₹", layout="wide")
    style = Path(__file__).with_name("ui").joinpath("explorer.css").read_text(encoding="utf8")
    st.markdown(
        f"""<style>{style}</style>
<div class="brand"><span class="brandmark"><svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
<path d="M5 18V13M12 18V6M19 18V10" stroke="white" stroke-width="4" stroke-linecap="round"/></svg></span>
IPO Explorer <span>India mainboard</span></div>""",
        unsafe_allow_html=True,
    )
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        page = (
            st.segmented_control(
                "Page", [DASH, DETAILS, CHAT], default=DASH, key="page", label_visibility="collapsed"
            )
            or DASH
        )
        refresh = st.button("Refresh public data", icon=":material/refresh:") if public_enabled() else False
    # A long list can leave the next page scrolled past the selected company.
    # Only run this static script on page changes, never on calculator edits.
    if st.session_state.get("last_screen", page) != page:
        st.html(
            """<script>
            document.querySelector('[data-testid="stMain"]')?.scrollTo({top:0, behavior:'instant'});
            </script>""",
            unsafe_allow_javascript=True,
        )
    st.session_state.last_screen = page
    try:
        rules = Rules(
            months=os.getenv("IPO_LOOKBACK_MONTHS", "24"), minimum=os.getenv("IPO_MIN_COMPARABLES", "8")
        )
    except ValueError:
        st.warning("Invalid comparison settings. Using 24 months and 8 IPOs.")
        rules = Rules()
    agent = None
    if public_enabled():
        try:
            agent = get_agent(cache_path(), refresh_minutes())
        except (sqlite3.Error, OSError):
            st.warning("Public cache unavailable. Use private entries below.")
    with st.spinner("Checking mainboard IPOs…"):
        desk = Desk(agent, rules, refresh, subscription_enabled(), filings=page in (DETAILS, CHAT))
    for warning in desk.warnings:
        st.warning(warning)
    state = st.session_state
    if agent:
        market_panel(desk)
    rows, _ = merge_records(desk.public + state.get("private", []))
    records = {
        x.slug or f"{x.name}|{x.open_date}|{x.symbol}": x
        for x in rows
        if x.board == "Mainboard" and (desk.active(x) or x.status(desk.today) == "Dates unavailable")
    }
    evidence = state.setdefault("evidence", {})

    def report(key):
        try:
            return desk.report(
                records[key], evidence.setdefault(key, Evidence()), state.get("references", [])
            )
        except ExcludedOffer as excluded:
            st.warning(f"{excluded} has a non-mainboard classification. Choose another IPO.")
            if page == DASH:
                return None
            st.stop()

    if page == DASH:
        dashboard(records, report, rules.minimum, navigate, DETAILS)
    else:
        try:
            client = GroqClient.from_settings(st.secrets)
        except (FileNotFoundError, KeyError):
            client = GroqClient.from_settings()
        if page == CHAT:
            assistant(records, report, client)
        elif records:
            keys = list(records)
            selected = state.get("selected")
            key = st.selectbox(
                "Choose an IPO",
                keys,
                index=keys.index(selected) if selected in keys else 0,
                format_func=lambda k: records[k].name,
                key="picker",
            )
            state.selected = key
            with st.spinner(
                "Checking the prospectus and annual figures. A first download can take a moment."
            ):
                selected_report = report(key)
            details(key, selected_report, evidence[key], desk, client)
        else:
            st.info("No IPO selected. Add an IPO below or refresh the public data.")
    if page != CHAT:
        private_entries()
    with st.expander("Sources and refresh times"):
        for name, stamp in dict(desk.receipts).items():
            stale = utc_now() - stamp > timedelta(minutes=refresh_minutes())
            st.caption(f"{name} · retrieved {when(stamp)}" + (" · stale" if stale else ""))
    st.markdown(
        "[The IPO List (theipolist.in)](https://theipolist.in/ipo-data) · "
        "[ipos.markets](https://ipos.markets/data) · "
        "[IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) · "
        "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"
    )
    st.caption(
        "Personal research only. Verify offer terms in the official documents before making a decision."
    )


if __name__ == "__main__":
    main()
