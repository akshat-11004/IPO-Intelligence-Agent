import os
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from pydantic import ValidationError

from agents.conversation_memory import ConversationMemory
from agents.groq_chat import GroqChat
from agents.ipo_analysis import ipo_identity
from agents.ollama import OllamaRouter, OllamaSettings
from agents.orchestrator import IPOAgent, MAX_QUERY_LENGTH
from config.strategy import StrategyConfig
from data_sources.import_provider import validation_summary
from ui.analysis_demo import demo_inputs, demo_listing_sample
from ui.analysis_inputs import session_evidence
from ui.dashboard import local_time
from ui.strategy_settings import save_strategy, strategy


STARTERS = (
    "Which IPOs are currently open?", "Show upcoming mainboard IPOs.",
    "Which IPOs match my strategy?", "Compare the top three IPOs.",
    "Analyse current market conditions.", "Show my investment strategy.",
)
BOARDS = ["Mainboard", "SME", "Mainboard and SME"]
RISKS = ["Low", "Moderate", "High"]


def plain_markdown(value):
    return re.sub(r"([\\`*_\[\]<>&!#|~])", r"\\\1", value)


def sidebar(config: StrategyConfig, private_only: bool, groq: GroqChat):
    with st.sidebar:
        st.subheader("Research strategy")
        with st.form(f"chat-strategy:{config.version}"):
            target = st.number_input("Profit target (%)", 0.0, 100.0, config.profit_target_pct)
            days = st.number_input("Maximum holding period (days)", 1, 365, config.holding_days)
            board = st.selectbox("Preferred board", BOARDS, index=BOARDS.index(config.preferred_board))
            risk = st.selectbox("Risk tolerance", RISKS, index=RISKS.index(config.risk_tolerance))
            if st.form_submit_button("Save research strategy"):
                updated = StrategyConfig.model_validate(config.model_dump() | {
                    "profit_target_pct": target, "holding_days": days,
                    "preferred_board": board, "risk_tolerance": risk,
                })
                if updated != config:
                    save_strategy(updated)
                    st.rerun()
        router = None
        if os.environ.get("IPO_ENABLE_LOCAL_OLLAMA") == "1" and st.toggle("Use local Ollama"):
            with st.expander("Ollama settings", expanded=True):
                url = st.text_input("Ollama server URL", "http://127.0.0.1:11434")
                model = st.text_input("Installed model name")
                timeout = st.number_input("Ollama timeout (seconds)", .25, 12.0, 4.0)
                temperature = st.number_input("Temperature", 0.0, 1.0, 0.0)
                tokens = st.number_input("Maximum response tokens", 32, 384, 128)
                if model:
                    try:
                        router = OllamaRouter(OllamaSettings(url=url, model=model, timeout=timeout,
                                                            temperature=temperature, max_tokens=tokens))
                    except ValidationError as error:
                        st.error(validation_summary(error))
                else:
                    st.caption("Enter an installed model name to enable routing for unfamiliar questions.")
        if router:
            st.caption("Local Ollama routing")
        elif groq.configured:
            st.caption("Groq chat · Rule-based IPO tools")
        else:
            st.caption("Groq key missing · Rule-based IPO tools available")
        developer = st.checkbox("Show developer trace")
        refresh = st.button("Refresh assistant data", disabled=private_only)
    return router, developer, refresh


def assistant_page(records, provider, cross_check, public_catalog, demo, data_mode, catalog_message=None):
    st.header("AI Assistant")
    config = strategy()
    try:
        groq = GroqChat.from_settings(st.secrets)
    except (FileNotFoundError, ValueError):
        groq = GroqChat.from_settings()
    router, developer, refresh = sidebar(config, provider is None, groq)
    memory = st.session_state.setdefault("ipo_chat_memory", ConversationMemory())
    launched, selected = st.session_state.pop("chat_launch", ("", ()))
    catalog_lookup = {ipo_identity(ipo): ipo for ipo in records}
    if catalog_lookup:
        context_key = f"chat-ipo-context:{data_mode}"
        if len(selected) == 1 and selected[0] in catalog_lookup:
            st.session_state[context_key] = selected[0]
        context = st.selectbox(
            "IPO context (optional)", list(catalog_lookup), index=None, key=context_key,
            format_func=lambda key: f"{catalog_lookup[key].name} · {catalog_lookup[key].symbol or 'No symbol'}",
            placeholder="Choose an IPO for questions about this issue",
        )
        if not launched and context:
            selected = (context,)
    if st.button("Clear chat"):
        memory.clear(data_mode)
        st.rerun()
    active = memory.session(data_mode)
    for prompt, reply in active.turns:
        with st.chat_message("user"):
            st.markdown(plain_markdown(prompt))
        with st.chat_message("assistant"):
            show_response(reply, developer)
    suggestions = active.turns[-1][1].follow_ups if active.turns else STARTERS
    chosen = ""
    with st.expander("Suggested questions", expanded=not active.turns):
        for index, suggestion in enumerate(suggestions):
            if st.button(suggestion, key=f"ask-example-{index}"):
                chosen = suggestion
    prompt = st.chat_input("Ask about an IPO or your strategy", max_chars=MAX_QUERY_LENGTH)
    query = groq.redact(prompt or launched or chosen or ("Refresh the latest IPO data" if refresh else ""))
    if not query:
        return
    def read_evidence(key):
        if demo:
            issue = catalog_lookup.get(key) or (records[0] if records else None)
            if issue:
                return demo_inputs(issue)
        return session_evidence(key)

    from ui.ml_pages import current_models

    agent = IPOAgent(
        records, provider=provider, cross_check=cross_check,
        market_catalog=demo_listing_sample() if demo else public_catalog,
        evidence=read_evidence, memory=memory, ollama=router, groq=None if router else groq,
        catalog_message=catalog_message, prediction_models=current_models(), historical_dataset=st.session_state.get("private_historical_dataset"),
    )
    with st.chat_message("user"):
        st.markdown(plain_markdown(query))
    with st.chat_message("assistant"):
        with st.status("Working on your question…", expanded=False) as activity:
            response = agent.process_query(query, data_mode, config, selected_ids=selected)
            activity.update(label="Research complete" if response.trace else "Question reviewed", state="complete")
        show_response(response, developer)
    if response.updated_strategy is not None and response.updated_strategy != config:
        save_strategy(response.updated_strategy)
        st.rerun()


def show_response(response, developer):
    st.markdown(plain_markdown(response.text))
    provider_errors = [message for message in response.errors if "Groq" in message]
    for message in provider_errors:
        st.warning(plain_markdown(message))
    for table in response.tables:
        st.subheader(plain_markdown(table.title))
        st.dataframe(pd.DataFrame(table.rows), hide_index=True, width="stretch")
    for index, chart in enumerate(response.charts):
        st.caption(plain_markdown(chart.title))
        figure = go.Figure()
        for name, values in chart.series.items():
            trace = (go.Bar(x=chart.x, y=values, name=name) if chart.kind == "bar"
                     else go.Scatter(x=chart.x, y=values, name=name, mode="lines+markers"))
            figure.add_trace(trace)
        figure.update_layout(height=230, margin=dict(l=8, r=8, t=18, b=8),
                             legend=dict(orientation="h", y=1.14))
        st.plotly_chart(figure, width="stretch", config={"displayModeBar": False},
                        key=f"chat-chart:{response.query_id}:{index}")
    if response.risk_warnings:
        with st.expander("Risk flags"):
            for line in response.risk_warnings:
                st.markdown(plain_markdown(line))
    if response.missing_information:
        with st.expander("Missing evidence"):
            for item in response.missing_information:
                st.markdown(plain_markdown(item))
    if response.trace or response.sources or response.errors or developer:
        with st.expander("Activity and sources"):
            st.caption(f"Mode · {response.mode}")
            if response.trace:
                st.dataframe(pd.DataFrame([{
                    "Tool": item.tool, "Status": item.status, "Duration (ms)": item.duration_ms,
                } for item in response.trace]), hide_index=True, width="stretch")
            for message in response.errors:
                if message not in provider_errors:
                    st.warning(plain_markdown(message))
            for source in response.sources[:20]:
                stamp = source.observed_at or source.snapshot_at
                kind = "Observed" if source.observed_at else "Snapshot"
                page = f" · PDF page {source.page}" if source.page else ""
                st.caption(f"{plain_markdown(source.name)}{page} · {kind} {local_time(stamp)} · "
                           f"Retrieved {local_time(source.retrieved_at)}")
                if source.url:
                    link = str(source.url).replace("(", "%28").replace(")", "%29")
                    st.markdown(f"[Open source]({link})")
            if developer:
                st.json({
                    "query_id": response.query_id, "classification": response.classification.model_dump(mode="json"),
                    "plan": [step.model_dump(mode="json") for step in response.plan],
                }, expanded=False)
