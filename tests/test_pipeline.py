from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest

from agents.chat_schemas import Intent
from agents.intent_classifier import classify, extract_parameters
from data_sources.historical_ipo import annual_rows
from data_sources.historical_prices import History
from data_sources.models import INDIA, IPO, IPOFields, Source
from ml.config import cutoff
from ml.feature_engineering import prior_listings
from ml.historical_data_collector import collect
from ml.history import merge, preserve_prebid, recover_schedules, restore_prebid, verified_bars
from ml.dataset_builder import snapshot
from ml.schemas import HistoricalInputs, Issue, Provenance
from ml.target_builder import targets


DAY = date(2024, 1, 8)
NOW = datetime(2024, 3, 1, tzinfo=INDIA)


def test_only_unique_mainboard_schedule_matches_are_used():
    row = dict(ipo_id="one", company_name="Fixture Limited", listing_date=DAY, issue_price=100)
    issue = dict(name="Fixture", offer_type="ipo", board="mainboard", symbol="FIX",
                 open="2024-01-01", close="2024-01-04", listing=str(DAY), price=100, subscription=90)
    for choices in ([issue, issue], [issue | {"board": "sme"}], [issue | {"price": 99}],
                    [issue | {"price": "bad"}], [issue | {"name": None}],
                    [issue | {"listing": "2024-01-09"}], [issue | {"close": str(DAY)}]):
        recover_schedules([row], dict(issues=choices, retrieved_at=NOW), [])
        assert "ipo_close_date" not in row
    recover_schedules([row], dict(issues=[issue], retrieved_at=NOW), [])
    assert row["ipo_close_date"] == date(2024, 1, 4) and row["nse_symbol"] == "FIX"
    assert row["catalog_retrieved_at"] == NOW and "subscription" not in row
    recover_schedules([row], dict(issues=[issue | {"close": "2024-01-03"}], retrieved_at=NOW), [])
    assert row["ipo_close_date"] == date(2024, 1, 4)


def test_catalog_preserves_prebid_terms_without_later_revisions_or_final_price(tmp_path):
    decision = cutoff(DAY)
    provider = Mock()
    def capture(minutes, high):
        stamp = decision + timedelta(minutes=minutes)
        source = Source(name="Fixture", snapshot_at=stamp, retrieved_at=stamp)
        fields = IPOFields(name="Fixture Limited", board="Mainboard", open_date=DAY - timedelta(days=3),
                           close_date=DAY, price_band_max_inr=high, issue_price_inr=high, qib_times=6)
        provider.catalog.return_value.data.records = [IPO.attributed(fields, source, "fixture")]
        return collect(provider=provider)[0]

    early = capture(-10, 110)
    preserve_prebid(early, tmp_path)
    preserve_prebid(early, tmp_path)
    preserve_prebid(capture(1, 120), tmp_path)
    assert len(list(tmp_path.glob("*.json"))) == 1
    issue = early.issues[0]
    raw = HistoricalInputs(issues=[issue], timestamp=NOW, attempted_start=DAY)
    restore_prebid(raw, tmp_path)
    assert {item.kind for item in raw.observations} == {"ipo", "subscription"}
    errors = []
    schedule = early.observations[0].model_copy(update={"data": {
        "name": issue.company, "board": issue.board, "close_date": DAY.isoformat()}})
    report, _, _ = snapshot(issue, decision, [schedule] + raw.observations, errors)
    assert not errors and report.ipo.price_band_max_inr == 110
    assert all("issue_price_inr" not in item.data for item in raw.observations)
    raw.issues = [issue.model_copy(update={"close_date": DAY + timedelta(days=1)})]
    raw.observations = []
    restore_prebid(raw, tmp_path)
    assert not raw.observations


def test_recent_listing_features_exclude_late_and_same_day_inputs_and_keep_ties():
    def listing(i, age, gain, late=False):
        seen = NOW + timedelta(hours=1) if late else NOW - timedelta(days=age)
        source = Source(name="Fixture", observed_at=seen, retrieved_at=seen)
        return IPO.attributed(IPOFields(name=f"Fixture {i}", board="Mainboard",
                              listing_date=NOW.date() - timedelta(days=age), listing_gain_percent=gain), source)
    recent = [listing(i, 3, i) for i in range(11)]
    assert prior_listings(recent[:1], NOW) == {"prior_ipo_count": 1}
    other = [listing(11, 0, 90), listing(12, -1, 90), listing(13, 1, 90, True), listing(14, 91, 90)]
    assert prior_listings(recent + other + [recent[0]], NOW) == {
        "prior_ipo_count": 11, "prior_ipo_median": 5, "prior_ipo_spread": 3, "prior_ipo_hit_rate": 1 / 11,
    }


def test_annual_download_checks_license_schema_and_cache(tmp_path):
    provider = Mock()
    info = dict(licenses=[{"name": "CC-BY-4.0"}], homepage="https://example.org/ipo",
                resources=[dict(rowCount=1, schema={"fields": [
                    {"name": "listing_price_inr", "description": "Listing-day opening price"}
                ]})])
    provider.get_json.side_effect = [info, "listing_price_inr\n120\n"]
    first = annual_rows(2021, provider, tmp_path, DAY)
    assert first["rows"][0]["listing_price_inr"] == "120"
    assert annual_rows(2021, provider, tmp_path, DAY) == first
    assert provider.get_json.call_count == 2
    provider.get_json.side_effect = [{"licenses": []}]
    with pytest.raises(ValueError, match="license"):
        annual_rows(2022, provider, tmp_path, DAY)


def test_candles_resume_and_configured_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("UPSTOX_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr("data_sources.historical_prices.time.sleep", lambda _: None)
    provider = Mock(side_effect=TimeoutError())
    monkeypatch.setattr("data_sources.historical_prices.yahoo", provider)
    fallback = Mock(return_value=pd.DataFrame({"Close": [105]}, index=[str(DAY)]))
    monkeypatch.setattr("data_sources.historical_prices.upstox", fallback)
    client = History(tmp_path)
    with pytest.raises(ValueError, match="TimeoutError"):
        client.read("FIX.NS", DAY, DAY, "ISIN")
    assert not fallback.called
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "fixture")
    first = client.read("FIX.NS", DAY, DAY, "ISIN")
    assert first.iloc[0].Close == 105
    assert client.read("FIX.NS", DAY, DAY, "ISIN").iloc[0].Close == 105
    fallback.assert_called_once()
    provider.side_effect = None
    tomorrow = DAY + timedelta(days=1)
    provider.return_value = pd.DataFrame({"Close": [110]}, index=[str(tomorrow)])
    assert len(client.read("FIX.NS", DAY, tomorrow, "ISIN")) == 2
    provider.assert_called_with("FIX.NS", tomorrow, tomorrow)


def test_duplicate_names_match_only_listing_day_and_keep_missing_optional_values():
    source = Provenance(name="Fixture", url="https://example.org/ipo", observed_at=NOW, retrieved_at=NOW)
    item = Issue(ipo_id="one", company="Fixture Company", board="Mainboard", listing_date=DAY,
                 close_date=DAY - timedelta(days=4), symbol="FIX", source=source)
    raw = HistoricalInputs(issues=[item, item], timestamp=NOW, attempted_start=DAY)
    annual = {(DAY, "fixturecompany"): dict(company_name="Fixture Company Limited", listing_date=DAY,
                                           listing_open=105, issue_price=100)}
    errors = []
    result = merge(annual, raw, errors)
    assert len(result) == 1 and result[0]["ipo_id"] == "one"
    assert result[0]["nse_symbol"] == "FIX" and result[0]["minimum_investment"] is None
    assert "duplicate" in errors[0]


def test_verified_open_usable_without_bars_and_split_or_mismatched_candle_is_excluded():
    source = Provenance(name="Fixture", url="https://example.org/ipo", observed_at=cutoff(DAY),
                        retrieved_at=NOW, availability="public_event")
    item = Issue(ipo_id="one", company="Fixture Company", board="Mainboard", listing_date=DAY,
                 close_date=DAY - timedelta(days=4), listing_open=110, final_issue_price=100, source=source)
    outcome = targets(item, [], NOW)
    assert outcome.target_listing == outcome.target_30_days == 1
    assert outcome.first_target_day == 1 and outcome.thirty_day_train_at.date() == DAY + timedelta(days=30)
    assert targets(item, [], cutoff(DAY) - timedelta(days=1)).target_listing is None
    assert targets(item.model_copy(update={"listing_open": 105}), [], NOW).target_30_days is None
    row = {"listing_date": DAY, "listing_open": 110, "ipo_id": "one", "nse_symbol": "FIX"}
    for day, opening, action in ((DAY, 55, 2), (DAY, 100, 0), (DAY + timedelta(days=1), 110, 0)):
        errors = []
        frame = pd.DataFrame([dict(date=day, open=opening, stock_splits=action)])
        assert verified_bars(row, frame, errors) == []
        assert errors


@pytest.mark.parametrize("question", [
    "When was the model last trained?", "Which model is being used?",
    "How many IPOs was the model trained on?", "What is the model's actual accuracy?",
])
def test_model_metadata_queries_stay_local(question):
    assert classify(question, extract_parameters(question, DAY)) == [Intent.MODEL_PERFORMANCE]

