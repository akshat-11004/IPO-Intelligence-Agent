from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, TypeAdapter

from agents.chat_schemas import Inputs, Intent
from ml.config import TARGETS
from ml.dataset_builder import OUTCOME_COLUMNS
from ml.model_registry import ModelRegistry
from ml.predict import IPOPredictionService, PredictionResult, load_models
from ml.time_series_split import known_label


TargetName = Literal["listing_classifier", "thirty_day_classifier", "listing_regressor"]
PREDICTION_TOOLS = {
    "predict_listing_gain": "listing_classifier", "predict_30_day_target": "thirty_day_classifier",
    "predict_listing_return": "listing_regressor",
}
ML_ROUTES = {
    **dict.fromkeys((*PREDICTION_TOOLS, "explain_prediction"), Intent.PREDICTION.value),
    "get_model_performance": Intent.MODEL_PERFORMANCE.value,
    "get_model_metadata": Intent.MODEL_PERFORMANCE.value,
    "get_historical_success_rate": Intent.HISTORICAL_SUCCESS.value,
    "get_dataset_quality_report": Intent.DATASET_QUALITY.value,
}


class PredictionArgs(Inputs):
    issue_id: str = Field(min_length=1, max_length=350)


class ModelArgs(Inputs):
    target: TargetName | None = None


class HistoryArgs(ModelArgs):
    issue_id: str | None = Field(default=None, max_length=350)


class Forecast(BaseModel):
    ipo_id: str
    company: str
    results: list[PredictionResult]


class ModelReport(BaseModel):
    target: str
    metadata: dict | None = None
    production: bool = False


class HistoryReport(BaseModel):
    target: str
    n: int = 0
    hits: int = 0
    success_rate: float | None = None
    as_of: datetime
    sector: str | None = None
    reason: str | None = None


class QualityReport(BaseModel):
    quality: dict | None = None
    version: str | None = None


def prediction(ctx, args, _, targets):
    issue = ctx.issue(args.issue_id)
    service = IPOPredictionService(ctx.analysis, models=ctx.prediction_models)
    results = service.predict(args.issue_id, ctx.as_of, ctx.inputs(args.issue_id), targets)
    return Forecast(ipo_id=args.issue_id, company=issue.name, results=results)


def model_report(ctx, args, _, full=False):
    registry = ModelRegistry()
    trusted = ctx.prediction_models if ctx.prediction_models is not None else load_models(registry)
    output = []
    for target in (args.target,) if args.target else TARGETS:
        active = trusted[target][1] if target in trusted else None
        latest = active or registry.status(target, "latest")
        allowed = {"version", "model_name", "eligible", "training_size", "trained_at", "usable_count",
                   "calibration", "schema_version", "dataset_version", "reason", "definition", "cutoff_policy"}
        if full:
            allowed |= {"test", "validation", "baseline_test", "loss_interval_95"}
        metadata = {key: value for key, value in latest.items() if key in allowed} if latest else None
        if metadata and full:
            for label in ("test", "validation", "baseline_test"):
                if label in metadata:
                    metadata[label] = {key: value for key, value in metadata[label].items() if
                                       key in {"n", "accuracy", "precision", "recall", "f1", "roc_auc",
                                               "pr_auc", "brier", "log_loss", "mae", "rmse", "r2"}}
        output.append(ModelReport(target=target, metadata=metadata, production=bool(active)))
    return output


def load_history(ctx):
    if ctx.historical_dataset is not None:
        return ctx.historical_dataset
    from ml.cli import read_dataset

    try:
        return read_dataset()
    except (OSError, ValueError):
        return None


def historical_rate(ctx, args, _):
    target = args.target or "listing_classifier"
    if target == "listing_regressor":
        target = "listing_classifier"
    sector = ctx.issue(args.issue_id).sector if args.issue_id else None
    answer = HistoryReport(target=target, as_of=ctx.as_of, sector=sector)
    dataset = load_history(ctx)
    if dataset:
        label = OUTCOME_COLUMNS[target]
        rows = [
            getattr(row.outcomes, label) for row in dataset.rows
            if (not sector or row.features.get("sector") == sector) and known_label(row, target)
            and known_label(row, target) < ctx.as_of and getattr(row.outcomes, label) is not None
        ]
        answer.n = len(rows)
        answer.hits = sum(rows)
        answer.success_rate = sum(rows) / len(rows) if rows else None
    if not answer.n:
        answer.reason = "No verified historical outcomes match this cohort."
    elif args.issue_id and sector is None:
        answer.reason = "The issuer’s sector is unavailable. The rate describes the full dataset cohort."
    return answer


def quality(ctx, args, _):
    dataset = load_history(ctx)
    return QualityReport(quality=dataset.quality, version=dataset.version) if dataset else QualityReport()


def register_ml_tools(add):
    for name, target in PREDICTION_TOOLS.items():
        add(name, TARGETS[target], PredictionArgs, Forecast,
            lambda ctx, args, deps, key=target: prediction(ctx, args, deps, (key,)), timeout=9)
    add("explain_prediction", "Explain available validated predictions",
        PredictionArgs, Forecast, lambda ctx, args, deps: prediction(ctx, args, deps, tuple(TARGETS)), timeout=9)
    add("get_model_performance", "Read recorded validation and test performance", ModelArgs, list[ModelReport],
        lambda ctx, args, deps: model_report(ctx, args, deps, full=True))
    add("get_model_metadata", "Read model version, sample size and status", ModelArgs, list[ModelReport], model_report)
    add("get_historical_success_rate", "Count verified outcomes before the request timestamp", HistoryArgs,
        HistoryReport, historical_rate)
    add("get_dataset_quality_report", "Read historical dataset coverage", Inputs, QualityReport, quality)
