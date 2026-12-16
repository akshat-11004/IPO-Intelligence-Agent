from datetime import date, timedelta

import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression, Ridge

from agents.ipo_analysis import IPOAnalysisService, ipo_identity
from data_sources.models import IPO, IPOFields, Source
from ml.calibration import calibrated, calibrators, threshold_on_validation
from ml.config import SCHEMA_VERSION, TARGETS, TrainingConfig, cutoff
from ml.feature_engineering import FEATURES
from ml.model_registry import ModelRegistry
from ml.predict import IPOPredictionService, load_models
from ml.preprocessing import frame, pipeline
from ml.schemas import Dataset, DatasetRow, Outcomes
from ml.time_series_split import expanding, known_label, labelled_rows, periods
from ml.train import choose_weight, train


def test_weight_and_cutoff_are_based_on_earlier_periods():
    y = np.array([0] * 4 + [1] * 16)
    prob = np.array([.81] * 4 + [.88] * 16)
    threshold, reports = threshold_on_validation(y, prob)
    assert .81 < threshold <= .88
    assert max(r["balanced_accuracy"] for r in reports) == 1
    assert threshold_on_validation(y, np.full(len(y), .9))[0] == .5
    assert choose_weight([(y, 1 - y, .8)], True)[0] == .25
    assert choose_weight([(y, y, .8)], True)[0] == 1
    assert choose_weight([(y, y, .0)], False)[0] == 1


def test_reconstructed_training_uses_only_complete_windows(history, monkeypatch):
    history.quality["reconstructed"] = True
    for row in history.rows[2:]:
        row.outcomes.max_return_pct = row.outcomes.listing_return_pct
    history.rows[-1].outcomes.max_return_pct = None
    monkeypatch.setattr("ml.train.EXPERIMENTS", {"demand": ("subscription",)})
    monkeypatch.setattr("ml.train.candidates", lambda *args: [("Logistic", LogisticRegression())])
    target = "thirty_day_classifier"
    original = periods(history.rows, target, 1)
    _, report = train(history, target)
    assert report["partial_windows_excluded"]["train"] == 2
    assert report["training_size"] == len(original[0]) - 2
    assert report["test"]["n"] == len(original[-1]) and not report["eligible"]


@pytest.fixture
def history():
    rows = []
    for index in range(112):
        decision = cutoff(date(2022, 1, 1) + timedelta(days=8 * index))
        hit = index % 2
        returns = 3 + 14 * hit + (index % 7) / 10
        values = dict.fromkeys(FEATURES) | {
            "issue_size_log": 4 + (index % 7) / 10, "investment_log": 7 + (index % 9) / 10,
            "qib_log": 0.7 + 3.3 * hit, "retail_log": 0.4 + 2.9 * hit,
            "sector": ("Utilities", "Industrials")[index % 2],
        }
        outcomes = Outcomes(listing_return_pct=returns, target_listing=hit, target_30_days=hit,
                            listing_known_at=decision + timedelta(days=5), thirty_day_known_at=decision + timedelta(days=35),
                            thirty_day_train_at=decision + timedelta(days=35))
        rows.append(DatasetRow(ipo_id=f"fixture-{index}", company=f"Fixture Industries {index}",
                               prediction_cutoff=decision, features=values, outcomes=outcomes))
    return Dataset(version="deterministic-test-fixture", schema_version=SCHEMA_VERSION, rows=rows,
                   quality={"board": "Mainboard"}, built_at=rows[-1].prediction_cutoff + timedelta(days=40))


def test_walk_forward_purges_immature_labels_and_keeps_dates_together(history):
    target = "thirty_day_classifier"
    rows = history.rows
    rows.append(rows[40].model_copy(update={"ipo_id": "same-date"}))
    rows[-2].outcomes.thirty_day_train_at = history.built_at + timedelta(days=1)
    usable = labelled_rows(history, target)
    assert len(usable) == len(rows) - 1
    train_rows, calibration, validation, test = periods(usable, target, 1)
    assert sum(any(row.ipo_id == "same-date" for row in part)
               for part in (train_rows, calibration, validation, test)) == 1
    for older, later in [*zip((train_rows, calibration, validation), (calibration, validation, test)),
                         *expanding(train_rows, target, 1)]:
        assert {row.prediction_cutoff.date() for row in older}.isdisjoint(
            row.prediction_cutoff.date() for row in later
        )
        assert max(known_label(row, target) for row in older) < later[0].prediction_cutoff - timedelta(days=1)


def test_preprocessing_and_probability_calibration():
    columns = ("qib_log", "retail_log", "sector")
    older = frame([{"qib_log": number, "retail_log": None if number == 1 else number, "sector": "A"}
                   for number in range(1, 9)], columns)
    later = frame([{"qib_log": 1e8, "retail_log": None, "sector": "Never seen"}], columns)
    fitted = pipeline(Ridge(), columns).fit(older, np.arange(len(older)))
    clip = fitted.named_steps["preprocess"].named_transformers_["numeric"].named_steps["clip"]
    assert clip.high_[0] < 9
    assert np.isfinite(fitted.predict(later)).all()
    probability = np.linspace(.02, .98, 100)
    truth = (probability >= .5).astype(int)
    options = dict(calibrators(probability, truth, 90))
    assert set(options) == {"raw", "sigmoid", "isotonic"}
    for method, calibration in options.items():
        result = calibrated(probability, method, calibration)
        assert all(0 <= value <= 1 for value in result)
        assert np.all(np.diff(result) >= 0)


@pytest.mark.parametrize("target", TARGETS)
def test_train_sealed_baselines_and_explanations(history, target, monkeypatch):
    monkeypatch.setattr("ml.train.EXPERIMENTS", {"all": ("structure", "subscription")})
    model, report = train(history, target, TrainingConfig(min_samples=40, min_train=20, min_calibration=6,
                          min_validation=6, min_test=8, min_eval_class=2, xgboost=False))
    assert model is not None and report["eligible"], report.get("reason")
    metric = "mae" if target == "listing_regressor" else "brier"
    assert report["test"][metric] < report["baseline_test"][metric]
    assert report["test"]["n"] == report["split_sizes"]["test"]
    assert report["permutation_importance"] and report["partial_dependence"]
    assert {trial["model"] for trial in report["search"]} >= {
        "Ridge" if metric == "mae" else "Logistic regression", "Random forest",
    }
    assert report["split_ranges"]["validation"][1] < report["split_ranges"]["test"][0]
    if metric == "mae":
        assert model.interval > 0
    else:
        assert "calibration" in report["test"] and report["validation_thresholds"]


def test_registry_and_live_inference_fail_closed(history, tmp_path, monkeypatch):
    monkeypatch.delenv("IPO_MODEL_SIGNING_KEY", raising=False)
    def candidates(classifier, _):
        yield "Ridge", Ridge(alpha=.2)

    monkeypatch.setattr("ml.train.candidates", candidates)
    target = "listing_regressor"
    monkeypatch.setattr("ml.train.EXPERIMENTS", {"structure": ("structure",)})
    for row in history.rows:
        row.features["issue_size_log"] += row.outcomes.target_listing * 3
        row.features["sector"] = None
    trained, metadata = train(history, target, TrainingConfig(min_samples=40, min_train=20, min_calibration=6,
                              min_validation=6, min_test=8, min_eval_class=2, xgboost=False))
    assert metadata["eligible"], metadata.get("reason")
    decision = cutoff(date(2027, 1, 15))
    seen = decision - timedelta(hours=1)
    metadata["trained_at"] = (decision - timedelta(days=30)).isoformat()
    registry = ModelRegistry(tmp_path)
    record = registry.save(target, metadata, trained)
    assert not load_models(registry)
    assert registry.promote(target) == record["version"]
    trusted = load_models(registry)
    source = Source(name="Fixture", observed_at=seen, retrieved_at=seen)
    fields = IPOFields(name="Fixture issue", close_date=decision.date(), board="Mainboard",
                       lot_size_shares=16, issue_size_cr=90, price_band_max_inr=100)
    issue = IPO.attributed(fields, source, slug="fixture-live")
    key = ipo_identity(issue)
    service = IPOPredictionService(IPOAnalysisService([issue]), models=trusted)
    forecast = service.predict_listing_return(key, decision)
    assert forecast.status == "Available" and forecast.coverage == 1
    assert forecast.interval and forecast.supporting_features
    assert service.predict_listing_return(key, seen).value is None

    sparse = IPO.attributed(fields.model_copy(update={"issue_size_cr": None}), source, slug="fixture-live")
    forecast = IPOPredictionService(IPOAnalysisService([sparse]), models=trusted).predict_listing_return(key, decision)
    assert forecast.status == "Unavailable" and forecast.coverage == .5 and "issue_size_log" in forecast.missing

    artifact = tmp_path / target / record["version"] / "pipeline.joblib"
    with artifact.open("ab") as file:
        file.write(b"tampered")
    monkeypatch.setattr("ml.model_registry.joblib.load", lambda _: pytest.fail("Untrusted artifact was deserialized"))
    assert not load_models(registry)


def test_insufficient_data_diagnostic_cannot_be_promoted(history, tmp_path):
    target = "listing_classifier"
    model, report = train(history, target, TrainingConfig(xgboost=False))
    assert model is not None and report["usable_count"] == 112 and not report["eligible"]
    registry = ModelRegistry(tmp_path)
    registry.save(target, report, model)
    with pytest.raises(ValueError, match="ineligible"):
        registry.promote(target)
