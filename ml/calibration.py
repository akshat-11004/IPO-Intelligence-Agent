import math

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from ml.evaluate import selection_at


def logits(p):
    clipped = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(clipped / (1 - clipped)).reshape(-1, 1)


def calibrated(p, method, fitted):
    if method == "sigmoid":
        return fitted.predict_proba(logits(p))[:, 1]
    if method == "isotonic":
        return fitted.predict(p)
    return p


def calibrators(prob, y, isotonic_samples):
    yield "raw", None
    yield "sigmoid", LogisticRegression(C=1, max_iter=500).fit(logits(prob), y)
    if len(y) >= isotonic_samples and min(np.bincount(y, minlength=2)) >= 25:
        yield "isotonic", IsotonicRegression(out_of_bounds="clip").fit(prob, y)


def threshold_on_validation(y, predicted):
    levels = {.5, .6, .7, .8}
    if len(y) >= 10:
        levels.update(map(float, np.quantile(predicted, [.2, .35, .5, .65, .8])))
    reports = [selection_at(y, predicted, value) for value in sorted(levels)]
    minimum = max(3, math.ceil(.1 * len(y)))
    enough = [report for report in reports if minimum <= report["selected"] <= len(y) - minimum
              and (report["balanced_accuracy"] or 0) > .5]
    if not enough:
        return .5, reports
    best = max(enough, key=lambda r: (r["balanced_accuracy"], r["precision_selected"], r["selected"]))
    return best["threshold"], reports


def interval_radius(y, prediction, alpha=.10):
    residuals = np.sort(np.abs(y - prediction))
    rank = math.ceil((len(residuals) + 1) * (1 - alpha))
    return float(residuals[rank - 1]) if rank <= len(residuals) else None
