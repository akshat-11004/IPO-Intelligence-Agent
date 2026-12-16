from collections import Counter
from datetime import datetime, timedelta

import numpy as np

from ml.dataset_builder import OUTCOME_COLUMNS
from ml.evaluate import evaluate


def monitor(entries, dataset, metadata):
    """Evaluate previously recorded predictions after outcome evidence becomes available."""
    labelled = {row.ipo_id: row for row in dataset.rows}
    values, predictions, drift, missing = [], [], Counter(), Counter()
    model_time = datetime.fromisoformat(metadata["trained_at"])
    recorded = set()
    for ipo_id, taken_at, result in sorted(entries, key=lambda item: item[1]):
        if (result.status != "Available" or result.model_version != metadata["version"]
                or result.target != metadata["target"] or model_time > taken_at or ipo_id in recorded):
            continue
        seen = labelled.get(ipo_id)
        if not seen or taken_at < seen.prediction_cutoff or taken_at - seen.prediction_cutoff > timedelta(hours=10):
            continue
        recorded.add(ipo_id)
        drift.update(result.warnings)
        missing.update(result.missing)
        known = (seen.outcomes.thirty_day_train_at if result.target == "thirty_day_classifier"
                 else seen.outcomes.listing_known_at)
        actual = getattr(seen.outcomes, OUTCOME_COLUMNS[result.target])
        if known and taken_at < known <= dataset.built_at and actual is not None:
            values.append(actual)
            predictions.append(result.value)
    report = {
        "known_outcomes": len(values), "missing_features": dict(missing), "drift_signals": dict(drift),
        "prediction_mean": float(np.mean(predictions)) if predictions else None,
        "test_prediction_mean": metadata.get("prediction_distribution", {}).get("mean"),
    }
    if len(values) >= 10:
        classifier = metadata["target"].endswith("classifier")
        live = evaluate(values, predictions, classifier, metadata.get("threshold", .5))
        loss = "brier" if classifier else "mae"
        baseline = metadata.get("test", {}).get(loss)
        report["observed_performance"] = live
        report["loss_change_vs_test"] = live[loss] - baseline if baseline is not None else None
    return report
