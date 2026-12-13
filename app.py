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
    options = ["Public and session data"] if public_enabled() else []
    mode = st.radio("Data mode", [*options, "Session data only", "Fictional demo"], horizontal=True)
    agent = None
    records = []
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
                st.warning("The public cache is unavailable. CSV and manual entry are available.")
            else:
                if result.message:
                    st.warning(result.message + (" Showing the last saved catalog." if result.data else ""))
                if result.data:
                    records = result.data.records
                    st.caption(f"Catalog retrieved {local_time(result.fetched_at)}. "
                               "The provider can infer the board when it is absent from the source filing.")
                    if result.data.skipped:
                        st.warning(f"{result.data.skipped} provider rows failed validation.")
                else:
                    st.info("The public catalog is unavailable. Import a CSV or add an IPO below.")
        private_imports()
        records, duplicates = merge_records(records + st.session_state.private_ipos)
        if duplicates:
            st.caption(f"Combined {duplicates} duplicate rows using matching issue identifiers.")
    render_watchlist(records, today, agent, subscription_enabled())
    st.divider()
    st.caption("Suitability scores and risk classifications will be added with the analysis engines.")


if __name__ == "__main__":
    main()
