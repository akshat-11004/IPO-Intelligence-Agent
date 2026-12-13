import json

import streamlit as st
from pydantic import ValidationError

from config.strategy import StrategyConfig, default_strategy
from data_sources.import_provider import validation_summary
from data_sources.models import utc_now
from database.analysis_archive import ResearchArchive
from services.scoring import LABELS


def archive() -> ResearchArchive:
    if "research_archive" not in st.session_state:
        st.session_state.research_archive = ResearchArchive()
    return st.session_state.research_archive


def strategy() -> StrategyConfig:
    if "strategy_config" not in st.session_state:
        save_strategy(default_strategy())
    return st.session_state.strategy_config


def save_strategy(config: StrategyConfig):
    st.session_state.strategy_config = config
    now = utc_now()
    archive().add("strategy", config.version, config, now, now)


def strategy_settings():
    st.header("Strategy settings")
    current = strategy()
    st.caption(f"Strategy version {current.version} · Settings apply to this browser session.")
    with st.form(f"strategy:{current.version}"):
        a, b = st.columns(2)
        target = a.number_input("Gross profit target (%)", 0.0, 100.0, current.profit_target_pct)
        holding = b.number_input("Maximum holding days", 1, 365, current.holding_days)
        enable_stop = a.checkbox("Enable stop-loss", current.stop_loss_pct is not None)
        stop = b.number_input("Stop-loss (%)", 0.01, 99.99, current.stop_loss_pct or 5.0)
        coverage = a.number_input("Minimum weighted data coverage (%)", 0.0, 100.0, current.minimum_coverage)
        net = b.number_input("Desired net return (%)", 0.0, 100.0, current.desired_net_return_pct)
        boards = ["Mainboard", "SME", "Mainboard and SME"]
        risks = ["Low", "Moderate", "High"]
        board = a.selectbox("Preferred board", boards, index=boards.index(current.preferred_board))
        risk = b.selectbox("Risk tolerance", risks, index=risks.index(current.risk_tolerance))
        col1, col2, col3 = st.columns(3)
        fixed = col1.number_input("Fixed round-trip charges (₹)", min_value=0.0, value=current.fixed_charges_inr)
        fee = col2.number_input("Selling fee (%)", 0.0, 99.99, current.sell_fee_pct)
        tax = col3.number_input("Tax assumption (%)", 0.0, 99.99, current.tax_pct)
        st.subheader("Factor weights")
        weights = {}
        col1, col2 = st.columns(2)
        for index, (key, label) in enumerate(LABELS.items()):
            weights[key] = (col1 if index % 2 == 0 else col2).number_input(
                label, 0.0, 100.0, current.weights[key], key=f"weight:{key}:{current.version}",
            )
        st.caption("Weights must total 100. Tax applies to positive proceeds after fees in the exit scenario.")
        advanced_fields = ("fit_thresholds", "gmp_percent_thresholds", "gmp_trend_pp_per_day",
                           "subscription_thresholds", "valuation_thresholds", "financial", "market", "freshness")
        with st.expander("Thresholds and freshness limits"):
            advanced = st.text_area("Thresholds JSON", json.dumps({
                key: current.model_dump(mode="json")[key] for key in advanced_fields
            }, indent=2), height=350)
        if st.form_submit_button("Save settings", type="primary"):
            try:
                thresholds = json.loads(advanced)
                if not isinstance(thresholds, dict) or set(thresholds) != set(advanced_fields):
                    raise ValueError("Keep all eight threshold and freshness fields in the JSON editor.")
                updated = StrategyConfig.model_validate({
                    **current.model_dump(), **thresholds, "profit_target_pct": target, "holding_days": holding,
                    "stop_loss_pct": stop if enable_stop else None, "weights": weights, "minimum_coverage": coverage,
                    "fixed_charges_inr": fixed, "sell_fee_pct": fee, "tax_pct": tax, "desired_net_return_pct": net,
                    "preferred_board": board, "risk_tolerance": risk,
                })
            except ValidationError as error:
                st.error(validation_summary(error))
            except ValueError as error:
                st.error(str(error))
            else:
                if updated != current:
                    save_strategy(updated)
                    st.rerun()
                st.success("Settings are already saved.")
    left, right = st.columns(2)
    left.download_button("Download settings JSON", current.model_dump_json(indent=2),
                         "ipo-strategy.json", mime="application/json")
    if right.button("Reset to defaults"):
        save_strategy(default_strategy())
        st.rerun()
    upload = st.file_uploader("Restore settings JSON", type="json", max_upload_size=1)
    if st.button("Import settings", disabled=upload is None) and upload is not None:
        try:
            config = StrategyConfig.model_validate_json(upload.getvalue())
        except ValidationError as error:
            st.error(validation_summary(error))
        else:
            if config != current:
                save_strategy(config)
                st.rerun()
            st.success("These settings are already active.")
