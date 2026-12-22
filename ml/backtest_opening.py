"""Run with python -m ml.backtest_opening against the existing point-in-time dataset."""

import json
from collections import defaultdict
from datetime import timedelta

import numpy as np
from sklearn.linear_model import QuantileRegressor
from sklearn.preprocessing import StandardScaler

from data_sources.models import INDIA, utc_now
from ml.config import DATA_DIR, SCHEMA_VERSION, cutoff
from ml.model_registry import atomic_write
from ml.opening_market import FEATURES, Bundle, Quantiles, Scores, Tested, model_path
from ml.schemas import Dataset


def outcome(r):
    return r.outcomes.listing_return_pct


def eligible(dataset):
    if dataset.schema_version != SCHEMA_VERSION or dataset.quality.get("board") != "Mainboard":
        raise ValueError("Expected a point-in-time mainboard dataset.")
    seen = set()
    result = []
    for r in dataset.rows:
        known = r.outcomes.listing_known_at
        day = r.prediction_cutoff.astimezone(INDIA).date()
        if (
            not known
            or outcome(r) is None
            or not r.listing_date
            or r.listing_date <= day
            or known.astimezone(INDIA).date() < r.listing_date
            or known > dataset.built_at
            or r.prediction_cutoff != cutoff(day)
        ):
            continue
        if r.ipo_id in seen:
            raise ValueError("Duplicate IPO in historical dataset.")
        seen.add(r.ipo_id)
        result.append(r)
    return sorted(result, key=lambda r: r.prediction_cutoff)


def complete(r, name):
    return all(
        isinstance(r.features.get(k), (int, float)) and np.isfinite(r.features[k]) for k in FEATURES[name]
    )


def fit(rows, name):
    x = np.asarray([[r.features[k] for k in FEATURES[name]] for r in rows])
    y = np.asarray([outcome(r) for r in rows])
    scale = StandardScaler().fit(x)
    weights = []
    for q in (0.25, 0.5, 0.75):
        reg = QuantileRegressor(quantile=q, alpha=0.025, solver="highs").fit(scale.transform(x), y)
        beta = reg.coef_ / scale.scale_
        weights.append([reg.intercept_ - beta @ scale.mean_, *beta.tolist()])
    return Quantiles(name=name, weights=weights, trained=len(rows))


def mature(rows, at):
    return [r for r in rows if r.prediction_cutoff < at and r.outcomes.listing_known_at < at]


def evaluate(rows, name, test_start):
    """Expanding quarterly origin. No same-day labels or random splits."""
    quarters = defaultdict(list)
    for r in rows:
        d = r.prediction_cutoff.astimezone(INDIA).date()
        if d >= test_start and complete(r, name):
            quarters[d.year, (d.month - 1) // 3].append(r)
    audit = []
    for group in quarters.values():
        origin = min(r.prediction_cutoff for r in group)
        train = [r for r in mature(rows, origin) if complete(r, name)]
        if len(train) < 100:
            continue
        model = fit(train, name)
        for r in group:
            history = [
                outcome(p)
                for p in mature(rows, r.prediction_cutoff)
                if p.listing_date >= r.prediction_cutoff.date() - timedelta(days=730)
            ]
            if len(history) < 8:
                continue
            lo, mid, hi = model.predict(r.features)
            audit.append(
                {
                    "ipo_id": r.ipo_id,
                    "cutoff": r.prediction_cutoff.isoformat(),
                    "latest_training_label": max(p.outcomes.listing_known_at for p in train).isoformat(),
                    "train": len(train),
                    "lower": lo,
                    "median": mid,
                    "upper": hi,
                    "actual": outcome(r),
                    "baseline": float(np.median(history)),
                }
            )
    if len(audit) < 40:
        raise ValueError("At least 40 out-of-sample results required.")

    def metric(fn):
        return float(np.mean([fn(a) for a in audit]))

    def hit(key):
        return metric(lambda a: np.sign(a[key]) == np.sign(a["actual"])) * 100

    scores = Scores(
        tested=len(audit),
        losses=sum(a["actual"] < 0 for a in audit),
        losses_identified=sum(a["actual"] < 0 and a["median"] < 0 for a in audit),
        predicted_gains=sum(a["median"] > 0 for a in audit),
        start=audit[0]["cutoff"][:10],
        end=audit[-1]["cutoff"][:10],
        mae=metric(lambda a: abs(a["median"] - a["actual"])),
        direction=hit("median"),
        coverage=100 * metric(lambda a: a["lower"] <= a["actual"] <= a["upper"]),
        baseline_mae=metric(lambda a: abs(a["baseline"] - a["actual"])),
        baseline_direction=hit("baseline"),
    )
    return scores, audit


def main():
    dataset = Dataset.model_validate_json((DATA_DIR / "dataset.json").read_bytes())
    rows = eligible(dataset)
    if len(rows) < 180 or dataset.built_at > utc_now():
        raise ValueError("Need at least 180 dated outcomes from a completed dataset.")
    dates = sorted({r.prediction_cutoff.date() for r in rows})
    start = dates[int(0.7 * len(dates))]
    variants = []
    report = {}
    print("Eligible dated outcomes", len(rows))
    for name in FEATURES:
        scores, report[name] = evaluate(rows, name, start)
        model = fit([r for r in rows if complete(r, name)], name)
        print(name, model.trained, scores)
        variants.append(Tested(model=model, scores=scores))
    bundle = Bundle(
        version=1,
        trained_at=utc_now(),
        dataset_at=dataset.built_at,
        latest_label=max(r.outcomes.listing_known_at for r in rows),
        variants=variants,
    )
    atomic_write(
        model_path().with_suffix(".audit.json"), json.dumps(report, allow_nan=False, indent=2).encode()
    )
    atomic_write(model_path(), bundle.model_dump_json(indent=2).encode())


if __name__ == "__main__":
    main()
