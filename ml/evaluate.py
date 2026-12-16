from collections import defaultdict

import numpy as np
from sklearn.calibration import calibration_curve
from sklearn.metrics import (
    accuracy_score, average_precision_score, balanced_accuracy_score, brier_score_loss, confusion_matrix,
    f1_score, log_loss, mean_absolute_error, median_absolute_error, precision_recall_curve,
    precision_score, r2_score, recall_score, roc_auc_score, roc_curve, root_mean_squared_error,
)


def selection_at(y, prob, threshold):
    selected = np.asarray(prob) >= threshold
    truth = np.asarray(y)
    negatives = sum(truth == 0)
    return {
        "threshold": threshold, "selected": int(sum(selected)), "selected_share": float(np.mean(selected)),
        "precision_selected": float(np.mean(truth[selected])) if selected.any() else None,
        "balanced_accuracy": float((selected[truth == 1].mean() + (~selected[truth == 0]).mean()) / 2)
        if 0 < negatives < len(truth) else None,
        "false_positive_rate": float(sum(selected & (truth == 0)) / negatives) if negatives else None,
        "actual_success_rate": float(np.mean(truth)),
    }


def score(y, prediction, classifier):
    return brier_score_loss(y, prediction) if classifier else mean_absolute_error(y, prediction)


def evaluate(y, pred, classifier, threshold=.5):
    truth, predicted = np.asarray(y), np.asarray(pred)
    if classifier:
        selected = predicted >= threshold
        truth_classes = np.unique(truth)
        result = {
            "n": len(truth), "positive": int(np.sum(truth)), "accuracy": accuracy_score(truth, selected),
            "balanced_accuracy": balanced_accuracy_score(truth, selected) if len(truth_classes) == 2 else None,
            "precision": precision_score(truth, selected, zero_division=0),
            "recall": recall_score(truth, selected, zero_division=0),
            "f1": f1_score(truth, selected, zero_division=0), "brier": brier_score_loss(truth, predicted),
            "log_loss": log_loss(truth, predicted, labels=[0, 1]),
            "confusion": confusion_matrix(truth, selected, labels=[0, 1]).tolist(),
            "selection": selection_at(truth, predicted, threshold),
        }
        observed, forecast = calibration_curve(truth, predicted, n_bins=8)
        result["calibration"] = {"observed": observed.tolist(), "predicted": forecast.tolist()}
        if len(truth_classes) == 2:
            fpr, tpr, _ = roc_curve(truth, predicted)
            prec, rec, _ = precision_recall_curve(truth, predicted)
            result.update(roc_auc=roc_auc_score(truth, predicted), pr_auc=average_precision_score(truth, predicted),
                          roc={"fpr": fpr.tolist(), "tpr": tpr.tolist()},
                          pr={"recall": rec.tolist(), "precision": prec.tolist()})
        return result
    return {
        "n": len(truth), "mae": mean_absolute_error(truth, predicted),
        "median_absolute_error": median_absolute_error(truth, predicted),
        "rmse": root_mean_squared_error(truth, predicted), "r2": r2_score(truth, predicted) if len(truth) >= 2 else None,
        "actual": truth.tolist(), "predicted": predicted.tolist(), "errors": (predicted - truth).tolist(),
    }


def slices(rows, y, predictions, classifier, threshold):
    output = {}
    groupings = {
        "sector": lambda row: row.features.get("sector") or "Unavailable",
        "market": lambda row: row.market_regime,
        "year": lambda row: str(row.prediction_cutoff.year),
    }
    for group, key in groupings.items():
        indices = defaultdict(list)
        for i, row in enumerate(rows):
            indices[key(row)].append(i)
        output[group] = {label: {"n": len(ids), "loss": score(y[ids], predictions[ids], classifier),
                                **(selection_at(y[ids], predictions[ids], threshold) if classifier else {})}
                         for label, ids in indices.items() if len(ids) >= 5}
    return output


def loss_interval(y, pred, rows, classifier, seed):
    # Resample decision days to preserve shared-day shocks.
    days = defaultdict(list)
    for i, row in enumerate(rows):
        days[row.prediction_cutoff.date()].append(i)
    groups = list(days.values())
    if len(groups) < 8:
        return None
    rng = np.random.default_rng(seed)
    losses = []
    for _ in range(200):
        idx = [i for group in rng.integers(0, len(groups), len(groups)) for i in groups[group]]
        losses.append(score(y[idx], pred[idx], classifier))
    return np.quantile(losses, [.025, .975]).tolist()
