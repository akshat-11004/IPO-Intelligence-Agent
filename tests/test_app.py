from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from agents.data_agent import FeedResult
from agents.ipo_analysis import ipo_identity
from data_sources.models import INDIA, utc_now
from ui.demo import demo_records


APP = Path(__file__).resolve().parents[1] / "archive" / "app.py"


def test_phase_one_demo_and_filters(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    assert not app.dataframe
    app.radio[0].set_value("Fictional demo").run()
    assert not app.exception
    assert [item.value for item in app.metric] == ["1", "1", "1"]
    assert "Fictional demo" in app.warning[0].value
    app.selectbox[0].set_value("SME").run()
    assert app.dataframe[0].value.iloc[0]["Company"] == "Demo Orchid Tools"
    app.selectbox[2].set_value(0).run()
    assert not app.exception
    assert app.metric[-1].value == "₹144,000.00"


def test_manual_entries_are_private_to_a_session(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP).run()
    next(field for field in app.text_input if field.label == "Company name").set_value("Fictional Private IPO")
    next(button for button in app.button if button.label == "Save IPO").click().run()
    assert not app.exception
    assert app.success[0].value == "IPO saved for this session."
    next(control for control in app.selectbox if control.label == "Issue status").set_value("All statuses").run()
    assert app.dataframe[0].value.iloc[0]["Company"] == "Fictional Private IPO"
    assert not AppTest.from_file(APP).run().dataframe
    next(button for button in app.button if button.label == "Clear session entries").click().run()
    assert not app.dataframe


def test_dashboard_stays_usable_when_provider_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "1")
    monkeypatch.setenv("IPO_CACHE_PATH", str(tmp_path / "public.sqlite3"))
    catalog = Mock(return_value=FeedResult(None, None, "Provider returned HTTP 503."))
    monkeypatch.setattr("agents.data_agent.DataAgent.catalog", catalog)
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert "Provider returned HTTP 503." in app.warning[0].value
    assert any(button.label == "Save IPO" for button in app.button)
    next(button for button in app.button if button.label == "Refresh public data").click().run()
    catalog.assert_called_with(True)


def test_phase_two_analysis_report_and_exit_smoke(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.radio[0].set_value("Fictional demo").run()
    app.selectbox[2].set_value(0).run()
    next(button for button in app.button if button.label == "Open detailed analysis").click().run()
    assert app.segmented_control[0].value == "IPO analysis"
    next(button for button in app.button if button.label == "Generate analysis").click().run()
    assert not app.exception
    report = app.session_state["current_demo_analysis"]
    assert report.suitability.classification == "Strong strategy fit"
    assert report.exit.target_price == 143
    downloads = {element.proto.label for element in app.get("download_button")}
    assert downloads >= {"Download report Markdown", "Download report JSON"}


def test_phase_two_comparison_and_settings_smoke(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.radio[0].set_value("Fictional demo").run()
    app.segmented_control[0].set_value("Compare IPOs").run()
    records = demo_records(utc_now().astimezone(INDIA).date())
    app.multiselect[0].set_value([ipo_identity(records[0]), ipo_identity(records[2])]).run()
    next(button for button in app.button if button.label == "Compare selected IPOs").click().run()
    assert not app.exception
    assert list(app.dataframe[0].value["Risk"]) == ["Low", "High"]
    app.segmented_control[0].set_value("Settings").run()
    next(field for field in app.number_input if field.label == "Gross profit target (%)").set_value(12.0)
    next(button for button in app.button if button.label == "Save settings").click().run()
    assert not app.exception
    assert app.session_state["strategy_config"].profit_target_pct == 12
    next(button for button in app.button if button.label == "Reset to defaults").click().run()
    assert app.session_state["strategy_config"].profit_target_pct == 10


def test_chat_page_submits_remembers_and_clears(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.radio[0].set_value("Fictional demo").run()
    app.segmented_control[0].set_value("AI Assistant").run()
    app.chat_input[0].set_value("Which IPOs are currently open?").run()
    assert not app.exception
    assert app.chat_message
    assert app.dataframe[0].value.iloc[0]["IPO"] == "Demo Harbour Cables"
    app.chat_input[0].set_value("Change my profit target to 15%.").run()
    assert not app.exception
    assert app.session_state["strategy_config"].profit_target_pct == 15
    assert len(app.session_state["ipo_chat_memory"].session("Fictional demo").turns) == 2
    next(button for button in app.button if button.label == "Clear chat").click().run()
    assert not app.chat_message
    assert app.session_state["strategy_config"].profit_target_pct == 15


def test_dashboard_to_assistant_passes_issue_context(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.radio[0].set_value("Fictional demo").run()
    app.selectbox[2].set_value(0).run()
    next(button for button in app.button if button.label == "Analyse this IPO").click().run()
    assert not app.exception
    assert app.segmented_control[0].value == "AI Assistant"
    response = app.session_state["ipo_chat_memory"].session("Fictional demo").turns[-1][1]
    assert "Demo Harbour Cables" in response.text and response.analyses


def test_free_text_chat_provider_followup_selection_and_failure(monkeypatch):
    from agents.groq_chat import GroqChat, GroqError, GroqReply

    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fixture_key")
    monkeypatch.delenv("IPO_ENABLE_LOCAL_OLLAMA", raising=False)
    calls = []

    def respond(self, question, history):
        calls.append((question, list(history)))
        if len(calls) == 1:
            return GroqReply(answer="GMP means grey market premium.")
        if len(calls) == 2:
            return GroqReply(answer="Divide the premium by the issue price.")
        raise GroqError("Groq’s rate limit was reached. Wait a moment and retry.")

    monkeypatch.setattr(GroqChat, "respond", respond)
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.radio[0].set_value("Fictional demo").run()
    app.segmented_control[0].set_value("AI Assistant").run()
    context = next(widget for widget in app.selectbox if widget.label == "IPO context (optional)")
    assert context.value is None
    app.chat_input[0].set_value("What is GMP?").run()
    app.chat_input[0].set_value("How is it calculated?").run()
    context = next(widget for widget in app.selectbox if widget.label == "IPO context (optional)")
    ipo = demo_records(utc_now().astimezone(INDIA).date())[0]
    context.set_value(ipo_identity(ipo)).run()
    app.chat_input[0].set_value("How does this IPO score against my 10% target?").run()
    assert len(calls) == 2 and calls[1][1] == [("What is GMP?", "GMP means grey market premium.")]
    app.chat_input[0].set_value("What is GMP?").run()
    assert not app.exception
    assert any("rate limit" in item.value for item in app.warning)
    turns = app.session_state["ipo_chat_memory"].session("Fictional demo").turns
    assert "₹143.00" in turns[-2][1].text
    assert "grey market premium" in turns[-1][1].text
    assert "gsk_fixture_key" not in str([item.value for item in app.markdown])
    app.segmented_control[0].set_value("Dashboard").run()
    assert not app.exception


def test_phase_four_pages_with_no_evidence_or_active_model(monkeypatch, tmp_path):
    from ml.config import UNAVAILABLE

    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    monkeypatch.setenv("IPO_MODEL_DIR", str(tmp_path / "models"))
    def missing_dataset():
        raise FileNotFoundError

    monkeypatch.setattr("ui.ml_pages.read_dataset", missing_dataset)
    app = AppTest.from_file(APP, default_timeout=15).run()
    app.segmented_control[0].set_value("Historical Dataset").run()
    assert not app.exception
    assert any("No historical dataset" in item.value for item in app.info)
    assert {element.proto.label for element in app.get("download_button")} >= {"Download issues header"}
    app.segmented_control[0].set_value("Model Performance").run()
    assert not app.exception
    assert [item.value for item in app.info].count(UNAVAILABLE) == 3
    app.segmented_control[0].set_value("Dashboard").run()
    app.radio[0].set_value("Fictional demo").run()
    next(box for box in app.checkbox if box.label == "Show ML prediction columns").check().run()
    assert not app.exception
    assert set(app.dataframe[0].value["Prediction status"]) == {"Unavailable"}


def test_phase_four_prediction_routes_use_local_tools_during_groq_failure(monkeypatch):
    from datetime import timedelta

    from agents.groq_chat import GroqChat, GroqError, GroqReply
    from agents.orchestrator import IPOAgent
    from data_sources.models import IPO, IPOFields, Source
    from ml.config import TARGETS, cutoff
    from ml.predict import PredictionResult

    now = cutoff(utc_now().astimezone(INDIA).date())
    issue = IPO.attributed(IPOFields(name="Sample Industries", board="Mainboard", close_date=now.date()),
                           Source(name="Fixture", observed_at=now, retrieved_at=now), slug="sample")
    calls = []

    def respond(self, question, history=()):
        calls.append(question)
        if len(calls) == 1:
            return GroqReply(tool="predict_30_day_target")
        raise GroqError("Groq timed out.")

    def local(self, issue_id, as_of, evidence, targets):
        assert issue_id == ipo_identity(issue)
        assert targets == ("thirty_day_classifier",)
        target = targets[0]
        return [PredictionResult(target=target, definition=TARGETS[target], status="Available", value=.637,
                                 unit="probability", coverage=.84, model_version="fixture-version",
                                 training_size=192, trained_at=now - timedelta(days=1), decision_cutoff=now)]

    monkeypatch.setattr(GroqChat, "respond", respond)
    monkeypatch.setattr("ml.predict.IPOPredictionService.predict", local)
    agent = IPOAgent([issue], clock=lambda: now, groq=GroqChat("fixture"), prediction_models={})
    reply = agent.process_query("Can you look into Sample Industries for me?", "user")
    assert "63.7%" in reply.text and "fixture-version" in reply.text
    assert "Groq timed out." in reply.errors
    assert len(calls) == 2

    performance = agent.process_query("How accurate is the model?", "user")
    assert performance.trace[0].tool == "get_model_performance"
    assert "training" in performance.text or "evidence" in performance.text or "usable" in performance.text.lower()
