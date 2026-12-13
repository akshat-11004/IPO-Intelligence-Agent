import streamlit as st


def open_chat(prompt="", issue_ids=()):
    st.session_state.workspace_page = "AI Assistant"
    st.session_state.chat_launch = (prompt, tuple(issue_ids))


def show_latest_shortlist(data_mode: str):
    memory = st.session_state.get("ipo_chat_memory")
    if memory is None:
        return
    conversation = memory.session(data_mode)
    reply = next((response for _, response in reversed(conversation.turns)
                  if any(item.tool == "rank_ipos" and item.status == "ok" for item in response.trace)
                  and any(table.title.endswith("complete") for table in response.tables)), None)
    if reply is None:
        return
    from ui.strategy_settings import strategy

    if reply.analyses and reply.analyses[0].strategy_version != strategy().version:
        st.caption("The strategy has changed. Run a new shortlist to apply its settings.")
        return
    st.caption("Latest shortlist from this chat session")
    for table in reply.tables:
        if table.title.endswith("complete"):
            st.write(table.title)
            st.dataframe(table.rows, hide_index=True, width="stretch")
