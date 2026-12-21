import logging
import sqlite3
from datetime import datetime

import streamlit as st

from agents.data_agent import DataAgent, merge_records
from config.settings import cache_path, public_enabled, refresh_minutes, subscription_enabled
from data_sources.ipo_provider import CREDIT_URL, NAME
from database.repository import PublicCache
from ui.dashboard import INDIA, local_time, private_imports, render_watchlist
from ui.demo import demo_records
from ui.strategy_settings import strategy_settings


@st.cache_resource
def get_agent(path, minutes):
    return DataAgent(PublicCache(path), minutes)


def main():
    st.set_page_config(page_title="IPO Intelligence Agent", page_icon="📊", layout="wide")
    st.markdown("""
        <style>
        .block-container { max-width: 76rem; padding-top: 3rem; padding-bottom: 3rem; }
        [data-testid="stMetric"] { background: #fff; }
        @media (max-width: 640px) { .block-container { padding-top: 2.4rem; } }
        </style>
        """, unsafe_allow_html=True)
    today = datetime.now(INDIA).date()
    st.title("IPO Intelligence Agent")
    st.caption(f"Indian public issues · {today:%d %b %Y} IST")
    st.write("Personal research only. Verify issue details against official filings before applying. "
             "IPO prices can fall and unofficial GMP can be unreliable.")
    page = st.segmented_control(
        "Page", ["Dashboard", "IPO analysis", "Compare IPOs", "AI Assistant", "Model Performance", "Historical Dataset", "Settings"],
        default="Dashboard", key="workspace_page", selection_mode="single",
    ) or "Dashboard"
    if page == "Settings":
        strategy_settings()
        return
    if page in {"Model Performance", "Historical Dataset"}:
        from ui.ml_pages import historical_page, performance_page

        (performance_page if page == "Model Performance" else historical_page)()
        return
    options = ["Public and session data"] if public_enabled() else []
    modes = [*options, "Session data only", "Fictional demo"]
    previous_mode = st.session_state.get("last_data_mode")
    mode = st.radio("Data mode", modes, index=modes.index(previous_mode) if previous_mode in modes else 0,
                    horizontal=True, key="data_mode")
    st.session_state.last_data_mode = mode
    agent = None
    records = []
    catalog = []
    catalog_message = None
    if mode == "Fictional demo":
        st.warning("Fictional demo. Every company and figure below is invented for testing the dashboard.")
        records = demo_records(today)
    else:
        if mode == "Public and session data":
            refresh = st.button("Refresh public data")
            st.link_button(NAME, CREDIT_URL)
            try:
                agent = get_agent(cache_path(), refresh_minutes())
                with st.spinner("Checking the public IPO catalog…", show_time=True):
                    result = agent.catalog(refresh)
            except (sqlite3.Error, OSError):
                logging.getLogger(__name__).exception("Public cache failed")
                agent = None
                catalog_message = "The public cache is unavailable."
                st.warning("The public cache is unavailable. CSV and manual entry are available.")
            else:
                if result.message:
                    catalog_message = result.message
                    st.warning(result.message + (" Showing the last saved catalog." if result.data else ""))
                if result.data:
                    records = result.data.records
                    catalog = result.data.records
                    st.caption(f"Catalog retrieved {local_time(result.fetched_at)}. "
                               "The provider can infer the board when it is absent from the source filing.")
                    if result.data.skipped:
                        st.warning(f"{result.data.skipped} provider rows failed validation.")
                else:
                    catalog_message = catalog_message or "The public catalog is unavailable."
                    st.info("The public catalog is unavailable. Import a CSV or add an IPO below.")
        if page == "Dashboard":
            private_imports()
        records, duplicates = merge_records(records + st.session_state.get("private_ipos", []))
        if duplicates:
            st.caption(f"Combined {duplicates} duplicate rows using matching issue identifiers.")
    demo = mode == "Fictional demo"
    if page == "IPO analysis":
        from ui.analysis import analysis_page

        analysis_page(records, agent, subscription_enabled(), catalog, demo)
    elif page == "Compare IPOs":
        from ui.analysis import compare_page

        compare_page(records, agent, subscription_enabled(), catalog, demo)
    elif page == "AI Assistant":
        from ui.assistant import assistant_page

        assistant_page(records, agent, subscription_enabled(), catalog, demo, mode, catalog_message)
    else:
        from ui.chat_navigation import open_chat, show_latest_shortlist

        st.button("Ask Agent", on_click=open_chat)
        render_watchlist(records, today, agent, subscription_enabled())
        st.subheader("Strategy-fit shortlist")
        show_latest_shortlist(mode)
        st.button("Evaluate open and upcoming IPOs", on_click=open_chat,
                  args=("Which open and upcoming IPOs match my strategy?",))


if __name__ == "__main__":
    main()
