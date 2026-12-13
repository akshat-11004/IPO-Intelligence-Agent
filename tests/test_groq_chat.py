import json

import pytest
import requests

from agents.chat_schemas import Intent
from agents.groq_chat import DEFAULT_GROQ_MODEL, GROQ_BASE_URL, GroqChat, GroqError
from agents.ipo_analysis import ipo_identity
from agents.orchestrator import IPOAgent
from config.strategy import default_strategy
from data_sources.models import INDIA, utc_now
from ui.analysis_demo import demo_inputs
from ui.demo import demo_records


def reply(monkeypatch, *responses):
    pending = iter(responses)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        value = next(pending)
        if isinstance(value, Exception):
            raise value
        response = requests.Response()
        response.status_code = value if isinstance(value, int) else 200
        payload = json.dumps({"choices": [{"message": {"content": json.dumps(value)}}]})
        response._content = payload.encode()
        return response

    monkeypatch.setattr("agents.groq_chat.requests.post", post)
    return calls


def test_groq_default_and_environment_precedence(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    assert GroqChat.from_settings().model == DEFAULT_GROQ_MODEL
    settings = {"GROQ_API_KEY": "config-key", "GROQ_MODEL": "config-model"}
    assert GroqChat.from_settings(settings).configured
    assert GroqChat.from_settings(settings).model == "config-model"
    monkeypatch.setenv("GROQ_API_KEY", "environment-key")
    monkeypatch.setenv("GROQ_MODEL", "environment-model")
    client = GroqChat.from_settings(settings)
    assert client.redact("environment-key") == "[redacted]"
    assert client.model == "environment-model"


def test_free_text_with_no_ipo_and_a_follow_up_send_recent_chat(monkeypatch):
    calls = reply(monkeypatch, {"answer": "GMP means grey market premium."},
                  {"answer": "Divide the premium by the issue price and multiply by 100."})
    agent = IPOAgent([], groq=GroqChat("gsk_fixture_key"))
    first = agent.process_query("What is GMP?", "test")
    follow_up = agent.process_query("How is it calculated?", "test")
    assert first.mode == follow_up.mode == "Groq"
    assert not first.referenced_ipos and not first.trace
    assert first.classification.intents == [Intent.GENERAL_QUESTION]
    assert "multiply by 100" in follow_up.text
    url, request = calls[1]
    assert url == GROQ_BASE_URL + "/chat/completions"
    assert request["json"]["model"] == DEFAULT_GROQ_MODEL
    assert request["headers"]["Authorization"] == "Bearer gsk_fixture_key"
    assert "gsk_fixture_key" not in json.dumps(request["json"])
    assert request["allow_redirects"] is False
    assert [item["content"] for item in request["json"]["messages"][1:]] == [
        "What is GMP?", first.text, "How is it calculated?",
    ]
    assert "gsk_fixture_key" not in first.model_dump_json() + follow_up.model_dump_json()


def test_unfamiliar_educational_query_needs_no_company(monkeypatch):
    calls = reply(monkeypatch, {"answer": "Investors can review the company prospectus before applying."})
    agent = IPOAgent([], groq=GroqChat("gsk_fixture_key"))
    response = agent.process_query("Where might a beginner read about a public offering?", "test")
    assert "company prospectus" in response.text and response.mode == "Groq"
    assert len(calls) == 1


def test_selecting_an_ipo_uses_tools_for_score_and_fresh_data(monkeypatch):
    calls = reply(monkeypatch)
    ipo = demo_records(utc_now().astimezone(INDIA).date())[0]
    agent = IPOAgent([ipo], evidence=lambda _: demo_inputs(ipo), groq=GroqChat("gsk_fixture_key"))
    key = ipo_identity(ipo)
    question = "How does this IPO score against my 10% target?"
    assert agent.process_query(question, "unselected").classification.clarification_required
    config = default_strategy().model_copy(update={"profit_target_pct": 15})
    scored = agent.process_query(question, "selected", config, selected_ids=[key])
    assert scored.referenced_ipos == [key]
    assert "100.0/100" in scored.text and "₹143.00" in scored.text
    assert "does not predict returns" in scored.text
    assert scored.updated_strategy is None
    assert "15%" in agent.process_query("Show my investment strategy.", "selected").text
    demand = agent.process_query("What is the latest subscription for this IPO?", "selected", selected_ids=[key])
    table = next(table for table in demand.tables if table.title.endswith("Subscription"))
    assert table.rows[0]["Multiple"] != "Unavailable"
    assert "IST" in table.rows[0]["Observation time"] and demand.observation_times
    current = agent.process_query("What is the latest share price of this IPO?", "selected", selected_ids=[key])
    assert "Live traded share prices are unavailable" in current.text
    assert "Upper price band assumption ₹130.00" in current.text
    assert not calls


def test_model_routes_data_question_without_supplying_numbers(monkeypatch):
    calls = reply(monkeypatch, {"tool": "analyse_subscription"})
    ipo = demo_records(utc_now().astimezone(INDIA).date())[1]
    agent = IPOAgent([ipo], groq=GroqChat("gsk_fixture_key"))
    response = agent.process_query("Can I see the uptake tally for Demo Cedar Logistics?", "test")
    assert response.mode == "Groq routing"
    assert "analyse_subscription" in response.executed_tools and "figures are unavailable" in response.text
    assert len(calls) == 1


def test_model_generated_ipo_figures_are_not_shown_without_a_tool(monkeypatch):
    calls = reply(monkeypatch, {"answer": "Demo Cedar Logistics received 42.75× bids."})
    ipo = demo_records(utc_now().astimezone(INDIA).date())[1]
    agent = IPOAgent([ipo], groq=GroqChat("gsk_fixture_key"))
    response = agent.process_query("Can I see the uptake tally for Demo Cedar Logistics?", "test")
    assert len(calls) == 1 and not response.executed_tools
    assert "42.75" not in response.text
    assert "did not identify a data tool" in response.errors[0]


@pytest.mark.parametrize(("response", "message"), [
    (401, "rejected the API key"), (429, "rate limit"),
    (requests.Timeout("private exception data"), "timed out"),
    (503, "temporarily unavailable"),
    ({"tool": "update_strategy_config"}, "unreadable response"),
])
def test_groq_failure_uses_offline_definition(monkeypatch, response, message):
    calls = reply(monkeypatch, response)
    agent = IPOAgent([], groq=GroqChat("gsk_fixture_key"))
    result = agent.process_query("What is GMP?", "test")
    assert message in result.errors[0]
    assert "grey market premium" in result.text and result.mode == "Rule-based"
    assert "private exception data" not in result.model_dump_json()
    assert len(calls) == 1


def test_missing_key_does_not_make_an_http_request(monkeypatch):
    calls = reply(monkeypatch)
    with pytest.raises(GroqError, match="GROQ_API_KEY"):
        GroqChat().respond("What is GMP?")
    assert not calls


def test_prompt_and_response_redact_the_key(monkeypatch):
    calls = reply(monkeypatch, {"answer": "This must stay private: gsk_fixture_key"})
    agent = IPOAgent([], groq=GroqChat("gsk_fixture_key"))
    result = agent.process_query("General question with gsk_fixture_key attached.", "test")
    assert "gsk_fixture_key" not in result.model_dump_json()
    assert "gsk_fixture_key" not in json.dumps(calls[0][1]["json"])
    assert "gsk_fixture_key" not in agent.memory.session("test").turns[-1][0]
