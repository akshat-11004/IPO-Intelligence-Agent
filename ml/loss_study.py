"""Train, calibrate and select before evaluating a single frozen loss classifier."""

import csv
import json
from collections import Counter
from datetime import date, datetime

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, QuantileRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from config.settings import cache_path
from config.strategy import default_strategy
from data_sources.analysis_models import SubscriptionObservation
from data_sources.models import utc_now
from database.repository import PublicCache
from ml.backtest_opening import eligible, mature, outcome
from ml.collect_demand import ARCHIVE
from ml.config import DATA_DIR, SCHEMA_VERSION, model_dir
from ml.issuer_features import ISSUER, calendar, demand_features
from ml.model_registry import ModelRegistry, atomic_write
from ml.opening_market import RECENT
from ml.schemas import Dataset
from services.opening import identity


def enrich(rows):
    with (DATA_DIR / "ipo_master.csv").open(encoding="utf-8-sig", newline="") as file:
        master = {r["ipo_id"]: r for r in csv.DictReader(file)}
    archived = json.loads(ARCHIVE.read_bytes()) if ARCHIVE.exists() else {}
    profiles = [json.loads(x[0]) for x in PublicCache(cache_path()).opening_profiles()]
    trace = {}
    for r in rows:
        at = r.prediction_cutoff
        fields = r.features
        term = master.get(r.ipo_id)
        key = (identity(r.company), str(r.listing_date))
        if (
            not term
            or (identity(term["company_name"]), term["listing_date"]) != key
            or term["ipo_close_date"] != str(at.date())
            or not term["ipo_open_date"]
            or not term["catalog_url"]
        ):
            continue
        opened = date.fromisoformat(term["ipo_open_date"])
        if opened >= at.date():
            continue
        fields.update(calendar(opened, at.date()))
        trace[r.ipo_id] = {
            "schedule": term["catalog_url"],
            "open": str(opened),
            "cutoff": at.isoformat(),
            "retrieved": term["catalog_retrieved_at"],
        }
        for item in profiles:
            if (
                (identity(item["name"]), item["listed"]) == key
                and datetime.fromisoformat(item["decision"]) == at
                and datetime.fromisoformat(item["published"]) <= at
            ):
                fields.update(
                    {k: v for k, v in item.get("inputs", {}).items() if k in ISSUER and v is not None}
                )
                trace[r.ipo_id]["captured"] = item
        matches = [
            x
            for x in archived.values()
            if (x["name"], x["listed"]) == key and datetime.fromisoformat(x["cutoff"]) == at
        ]
        if len(matches) == 1:
            observations = [SubscriptionObservation.model_validate(x) for x in matches[0]["rows"]]
            valid = [
                x
                for x in observations
                if x.day >= opened and x.source.url and x.source.observed_at and x.source.observed_at <= at
            ]
            fields.update(demand_features(valid, at))
            trace[r.ipo_id]["demand"] = [x.model_dump(mode="json") for x in valid]
    return trace


def candidates():
    yield "Logistic regression", LogisticRegression(C=0.25, max_iter=500)
    yield (
        "Random forest",
        RandomForestClassifier(n_estimators=160, min_samples_leaf=12, random_state=42, n_jobs=1),
    )
    try:
        from xgboost import XGBClassifier

        yield (
            "XGBoost",
            XGBClassifier(n_estimators=50, max_depth=2, learning_rate=0.05, random_state=42, n_jobs=1),
        )
    except ImportError:
        print("XGBoost unavailable")
    try:
        from lightgbm import LGBMClassifier

        yield (
            "LightGBM",
            LGBMClassifier(
                n_estimators=50, num_leaves=5, learning_rate=0.05, random_state=42, n_jobs=1, verbosity=-1
            ),
        )
    except ImportError:
        print("LightGBM unavailable")
    try:
        from catboost import CatBoostClassifier

        yield (
            "CatBoost",
            CatBoostClassifier(
                iterations=50,
                depth=3,
                learning_rate=0.05,
                random_seed=42,
                thread_count=1,
                verbose=False,
                allow_writing_files=False,
            ),
        )
    except ImportError:
        print("CatBoost unavailable")


def split(rows):
    days = sorted({r.prediction_cutoff for r in rows})
    a, b, c = [days[int(len(days) * f)] for f in (0.45, 0.58, 0.70)]
    return (
        mature(rows, a),
        [r for r in mature(rows, b) if r.prediction_cutoff >= a],
        [r for r in mature(rows, c) if r.prediction_cutoff >= b],
        [r for r in rows if r.prediction_cutoff >= c],
    )


def score(y, p, threshold, base):
    flag = p >= threshold
    loss = y == 1
    tp = int(sum(flag & loss))
    fp = int(sum(flag & ~loss))
    recall = tp / int(sum(loss))
    specificity = 1 - fp / int(sum(~loss))
    bins = np.minimum((p * 5).astype(int), 4)
    ece = sum(abs((p[bins == i] - y[bins == i]).sum()) for i in range(5)) / len(y)
    return {
        "n": len(y),
        "losses": int(sum(loss)),
        "caught": tp,
        "false_alarms": fp,
        "recall": recall,
        "precision": tp / max(1, tp + fp),
        "balanced": (recall + specificity) / 2,
        "accuracy": float(np.mean(flag == loss)),
        "brier": float(np.mean((p - y) ** 2)),
        "baseline": float(np.mean((base - y) ** 2)),
        "ece": float(ece),
    }


def passes(s):
    return (
        s["losses"] >= 10
        and s["recall"] >= 0.6
        and s["balanced"] >= 0.55
        and s["brier"] < s["baseline"]
        and s["ece"] <= 0.08
    )


def main():
    data = Dataset.model_validate_json((DATA_DIR / "dataset.json").read_bytes())
    rows = eligible(data)
    if data.built_at > utc_now() or len(rows) < 250:
        raise ValueError("Insufficient dated history")
    trace = enrich(rows)
    train, cal, valid, test = split(rows)
    names = (*RECENT, "bid_days", "close_weekday", *ISSUER)

    def counts(group):
        return {k: sum(r.features.get(k) is not None for r in group) for k in names}

    fields = [k for k, n in counts(train).items() if n >= max(40, len(train) * 0.25)]

    def xy(group):
        x = np.array([[r.features.get(k) for k in fields] for r in group], dtype=float)
        y = np.array([int(outcome(r) < 0) for r in group])
        if min(Counter(y).values()) < 5 or len(set(y)) < 2:
            raise ValueError("Both classes required")
        return x, y

    x, y = xy(train)
    xc, yc = xy(cal)
    xv, yv = xy(valid)
    base = float(y.mean())
    leaderboard = {}
    fitted = {}
    for name, estimator in candidates():
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), estimator)
        model.fit(x, y)
        calibrator = LogisticRegression(C=1.0).fit(model.predict_proba(xc)[:, 1:], yc)
        p = calibrator.predict_proba(model.predict_proba(xv)[:, 1:])[:, 1]
        thresholds = np.unique(p)
        threshold = max(thresholds, key=lambda t: score(yv, p, t, base)["balanced"])
        leaderboard[name] = score(yv, p, threshold, base) | {"threshold": float(threshold)}
        fitted[name] = (model, calibrator)
    winner = min(leaderboard, key=lambda n: leaderboard[n]["brier"])
    model, calibrator = fitted[winner]
    xt, yt = xy(test)
    p = calibrator.predict_proba(model.predict_proba(xt)[:, 1:])[:, 1]
    threshold = leaderboard[winner]["threshold"]
    held = score(yt, p, threshold, base)
    quantiles = []
    for q in (0.25, 0.5, 0.75):
        reg = make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            QuantileRegressor(quantile=q, alpha=0.025, solver="highs"),
        )
        reg.fit(x, [outcome(r) for r in train])
        quantiles.append(reg.predict(xt))
    lo, mid, hi = np.sort(quantiles, axis=0)
    actual = np.array([outcome(r) for r in test])
    metrics = {
        "mae": float(np.mean(abs(mid - actual))),
        "coverage": float(np.mean((lo <= actual) & (actual <= hi))),
    }
    allowed = passes(leaderboard[winner]) and passes(held) and any(k in fields for k in ISSUER)
    summary = {
        "target": "opening_loss",
        "strategy_version": default_strategy().version,
        "schema_version": SCHEMA_VERSION,
        "eligible": allowed,
        "fields": fields,
        "winner": winner,
        "validation": leaderboard,
        "test": held,
        "quantiles": metrics,
        "coverage": counts(rows),
        "sizes": list(map(len, (train, cal, valid, test))),
        "built": utc_now().isoformat(),
        "latest": max(r.outcomes.listing_known_at for r in rows).isoformat(),
        "start": test[0].prediction_cutoff.isoformat(),
        "end": test[-1].prediction_cutoff.isoformat(),
    }
    meta = ModelRegistry().save("opening_loss", summary, (model, calibrator))
    audit = [
        {
            "ipo": r.ipo_id,
            "cutoff": r.prediction_cutoff.isoformat(),
            "actual": outcome(r),
            "alert": bool(v >= threshold),
            "lower": l,
            "median": m,
            "upper": h,
        }
        for r, v, l, m, h in zip(test, p, lo, mid, hi, strict=True)
    ]
    for path, value in [("issuer_evidence", trace), ("loss_audit", audit), ("loss_results", meta)]:
        atomic_write(model_dir() / (path + ".json"), json.dumps(value, allow_nan=False, indent=2).encode())
    print(summary["sizes"], summary["coverage"], winner, held, metrics, allowed)


if __name__ == "__main__":
    main()
