import itertools
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from agents.loss_agent import probability
from data_sources.models import INDIA, IPOFields
from data_sources.opening_provider import disclosure
from ml.issuer_features import calendar, demand_features
from ml.loss_study import passes, score, split

AT = datetime(2025, 4, 15, 14, tzinfo=INDIA)


def test_cutoff_filter_precedes_daily_aggregation():
    issue = IPOFields(name="Fixture", open_date="2025-04-10", close_date=AT.date())
    http = Mock()
    http.get_json.return_value = {
        "slug": "fixture",
        "open_date": str(issue.open_date),
        "close_date": str(issue.close_date),
        "offer_type": "ipo",
        "board": "mainboard",
        "subscription": {
            "snapshots": [
                {
                    "as_of": (AT + timedelta(minutes=minutes)).isoformat(),
                    "net_offered": 10,
                    "categories": {"QIB": {"times": value}, "RII": {"times": 0}},
                }
                for minutes, value in [(-3, 2), (30, 900)]
            ]
        },
    }
    rows = disclosure(http, "fixture", issue, as_of=AT).demand
    assert len(rows) == 1 and rows[0].qib == 2
    assert demand_features(rows, AT) == {"qib_log": pytest.approx(np.log(3)), "retail_log": 0}
    assert not demand_features(rows, AT - timedelta(hours=1))
    assert not demand_features(rows + [rows[0].model_copy(update={"qib": 5})], AT).get("qib_log")
    assert not demand_features([rows[0].model_copy(update={"status": "Final"})], AT)


def test_purged_chronological_selection():
    rows = [
        SimpleNamespace(
            prediction_cutoff=AT + timedelta(days=i),
            outcomes=SimpleNamespace(listing_known_at=AT + timedelta(days=i + 6)),
        )
        for i in range(200)
    ]
    groups = split(rows)
    assert len(groups[-1]) == 60
    for previous, current in itertools.pairwise(groups):
        assert max(r.outcomes.listing_known_at for r in previous) < min(r.prediction_cutoff for r in current)


def test_loss_metrics_keep_false_alarms_visible_and_gate_unvalidated_model():
    scores = score(np.array([1, 1, 0, 0, 0]), np.array([0.7, 0.3, 0.6, 0.2, 0.1]), 0.5, 0.4)
    assert scores["caught"] == 1 and scores["false_alarms"] == 1
    assert scores["accuracy"] == 0.6 and scores["recall"] == 0.5
    assert not passes(scores)
    assert not passes(scores | {"losses": 40, "recall": 1, "brier": 0.8})
    assert probability(None, {"eligible": False}) is None


def test_only_observed_schedule_dates():
    assert not calendar(None, AT.date())
    assert not calendar(AT.date(), AT.date())
    assert calendar(AT.date() - timedelta(days=3), AT.date())["bid_days"] == 4
