from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from agents.data_agent import FeedResult


APP = Path(__file__).resolve().parents[1] / "app.py"


def test_phase_one_demo_and_filters(monkeypatch):
    monkeypatch.setenv("IPO_ENABLE_PUBLIC_FEEDS", "0")
    app = AppTest.from_file(APP).run()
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
