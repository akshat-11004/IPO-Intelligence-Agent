from datetime import date, datetime, timedelta
from math import log1p

import pytest
from pydantic import ValidationError

from data_sources.models import INDIA
from ml.config import cutoff, window_end
from ml.dataset_builder import build
from ml.historical_data_collector import header, read_csv_files
from ml.schemas import Bar, HistoricalInputs, Issue, Observation, Provenance
from ml.target_builder import targets


LISTING = date(2025, 1, 6)
CLOSE = date(2025, 1, 2)
CAPTURE = datetime(2025, 3, 5, 12, tzinfo=INDIA)


def archived(day, hour=12):
    at = datetime(day.year, day.month, day.day, hour, tzinfo=INDIA)
    return Provenance(name="Verified source fixture", url="https://example.org/archive", observed_at=at,
                      published_at=at, retrieved_at=CAPTURE, availability="archived_publication")


@pytest.fixture
def issue():
    return Issue(ipo_id="fixture-1", company="Fixture Industries", close_date=CLOSE, listing_date=LISTING,
                 exchange="NSE", final_issue_price=100, board="Mainboard", source=archived(CLOSE, 18),
                 expected_sessions=[LISTING, LISTING + timedelta(days=1), window_end(LISTING)],
                 calendar_url="https://example.org/calendar", calendar_certified_at=CAPTURE)


def bar(day, *, opening=105, high=109, factor=1, symbol="FIXTURE", volume=100):
    return Bar(ipo_id="fixture-1", session=day, symbol=symbol, exchange="NSE", open=opening,
               high=high, low=opening - 5, close=opening, volume=volume, original_share_factor=factor,
               actions_verified=True, source=archived(day, 16))


def observation(kind, data, day=CLOSE, hour=12):
    return Observation(ipo_id="fixture-1", kind=kind, data=data, source=archived(day, hour))


def test_targets_use_open_high_and_listing_through_calendar_day_30(issue):
    rows = [bar(LISTING), bar(LISTING + timedelta(days=1)), bar(window_end(LISTING), opening=106, high=110)]
    result = targets(issue, rows, CAPTURE)
    assert (result.target_listing, result.listing_return_pct, result.target_30_days) == (0, 5, 1)
    assert (result.first_target_day, result.max_return_pct, result.min_return_pct) == (30, 10, 0)
    assert result.holding_close_return_pct == 6
    rows[-1] = bar(window_end(LISTING))
    rows.append(bar(window_end(LISTING) + timedelta(days=1), high=145))
    assert targets(issue, rows, CAPTURE).target_30_days == 0
    rows[0] = bar(LISTING, opening=110, high=110)
    assert targets(issue, rows, CAPTURE).target_listing == 1


def test_incomplete_halt_split_conflict_and_outcome_availability(issue):
    first = bar(LISTING)
    split = bar(LISTING + timedelta(days=1), opening=51, high=55, factor=2, symbol="RENAMED")
    result = targets(issue, [first, split], datetime(2025, 1, 8, 12, tzinfo=INDIA))
    assert (result.target_30_days, result.first_target_day, result.max_return_pct) == (1, 2, None)
    assert result.thirty_day_train_at.date() == window_end(LISTING) + timedelta(days=1)
    assert targets(issue, [first], CAPTURE).target_30_days is None
    assert targets(issue, [first, split.model_copy(update={"volume": 0})], CAPTURE).target_30_days is None
    assert targets(issue, [first, split.model_copy(update={"actions_verified": False})], CAPTURE).target_30_days is None
    assert targets(issue, [first, split.model_copy(update={"exchange": "BSE"})], CAPTURE).target_30_days is None
    assert "Conflicting" in targets(issue, [first, bar(LISTING, high=111)], CAPTURE).notes[0]
    assert targets(issue.model_copy(update={"final_issue_price": None}), [first], CAPTURE).target_listing is None


def test_dataset_excludes_post_cutoff_evidence_and_matches_phase_two_features(issue):
    identity = {"name": issue.company, "board": "Mainboard", "close_date": str(CLOSE),
                "price_band_min_inr": 90, "price_band_max_inr": 100, "issue_size_cr": 200, "lot_size_shares": 10}
    original = observation("ipo", identity)
    raw = HistoricalInputs(issues=[issue], bars=[bar(LISTING, opening=110, high=112)], timestamp=CAPTURE,
                           attempted_start=CLOSE, observations=[
                               original,
                               observation("gmp", {"value_inr": 8}),
                               observation("gmp", {"value_inr": 99}, hour=16),
                               observation("ipo", identity | {"issue_size_cr": 999}, hour=15),
                               observation("subscription", {"day": str(CLOSE), "status": "Ongoing", "qib": 4, "retail": 0}),
                               observation("subscription", {"day": str(CLOSE), "status": "Final", "qib": 500}, hour=13),
                               observation("financial", {"period_end": {"bad": "period"}, "unit": "rupees"}),
                           ])
    dataset = build(raw)
    row = dataset.rows[0]
    assert (row.prediction_cutoff, row.outcomes.target_listing) == (cutoff(CLOSE), 1)
    assert row.features["gmp_pct"] == 8
    assert row.features["qib_log"] == pytest.approx(log1p(4))
    assert row.features["qib_retail"] is None
    assert row.features["issue_size_log"] == pytest.approx(log1p(200))
    assert "listing_return_pct" not in row.features
    assert dataset.quality["excluded_late_observations"] == 2
    assert len(dataset.quality["validation_messages"]) == 2
    assert dataset.quality["usable_by_target"]["listing_classifier"] == 1
    assert any(ref.retrieved_at == CAPTURE and ref.known < cutoff(CLOSE) for ref in row.evidence)

    raw.observations[0] = original.model_copy(update={"source": original.source.model_copy(update={
        "availability": "captured",
    })})
    revised = build(raw)
    assert revised.quality["cutoff_schedules_unverified"] == 1
    assert revised.quality["usable_by_target"]["listing_classifier"] == 0
    assert revised.rows[0].outcomes.target_listing == 1


def test_invalid_csv_and_duplicate_rows_are_audited(issue):
    result = read_csv_files({"issues": (",".join(header("issues")) + "\n" + "missing-fields\n").encode()})
    assert not result.issues and result.imported_errors
    with pytest.raises(ValidationError):
        Provenance(name="Invalid", observed_at=CAPTURE, retrieved_at=CAPTURE, availability="archived_publication")
    rows = [issue, issue.model_copy(update={"ipo_id": "copy"})]
    dataset = build(HistoricalInputs(issues=rows, timestamp=CAPTURE, attempted_start=CLOSE))
    assert not dataset.rows
    assert len(dataset.quality["validation_messages"]) == 2
