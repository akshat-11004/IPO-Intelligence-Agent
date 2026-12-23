"""Read the loss study independently of the optional training dependencies."""

import json
from datetime import datetime, timedelta

from ml.config import cutoff, model_dir
from ml.issuer_features import report_features


def study():
    try:
        data = json.loads((model_dir() / "loss_results.json").read_bytes())
        if (
            data["target"] == "opening_loss"
            and data["winner"] in data["validation"]
            and data["test"]["n"] > 0
        ):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        return None


def probability(report, results):
    if not results or not results.get("eligible") or not report.context or not report.ipo.close_date:
        return None
    try:
        from ml.model_registry import ModelRegistry

        (model, cal), meta = ModelRegistry().load("opening_loss", results["version"])
        if not (
            datetime.fromisoformat(meta["built"]) <= report.now <= cutoff(report.ipo.close_date)
            and report.now - datetime.fromisoformat(meta["latest"]) <= timedelta(days=120)
        ):
            return None
        features = report.context.features | report_features(report)
        row = [features.get(k) for k in meta["fields"]]
        if None in row:
            return None
        return float(cal.predict_proba(model.predict_proba([row])[:, 1:])[0, 1])
    except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
