from datetime import datetime, timedelta
import math
import sqlite3
from typing import Literal

from pydantic import BaseModel, Field

from agents.ipo_analysis import IPOAnalysisService, ipo_at, ipo_identity
from config.strategy import default_strategy
from data_sources.analysis_models import AnalysisInputs
from data_sources.ipo_provider import CatalogFeed
from data_sources.models import INDIA
from ml.config import TARGETS, UNAVAILABLE, cutoff
from ml.dataset_builder import demo_record
from ml.explainability import classify_drift, individual
from ml.feature_engineering import INDICATORS, features, observed
from ml.model_registry import ModelRegistry
from ml.preprocessing import frame


class PredictionResult(BaseModel):
    target: str
    definition: str
    status: Literal["Available", "Unavailable"] = "Unavailable"
    value: float | None = None
    unit: Literal["probability", "percent"]
    coverage: float | None = None
    model_version: str | None = None
    training_size: int | None = None
    trained_at: datetime | None = None
    decision_cutoff: datetime | None = None
    interval: tuple[float, float] | None = None
    validation: dict = Field(default_factory=dict)
    supporting_features: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    reason: str = UNAVAILABLE


def load_models(registry: ModelRegistry):
    models = {}
    for target in TARGETS:
        try:
            models[target] = registry.load(target)
        except (OSError, ValueError, KeyError, TypeError, ImportError, AttributeError, EOFError):
            continue
    return models


def predict_features(target, values, model, metadata, result):
    columns = metadata["feature_schema"]
    profile = metadata["feature_profile"]
    expected = [key for key in columns if key in profile and key not in INDICATORS]
    available = observed(values, expected)
    result.coverage = len(available) / len(expected) if expected else 0.0
    result.missing = [key for key in expected if key not in available]
    result.warnings.extend(classify_drift(values, profile))
    if result.coverage < metadata["min_inference_coverage"]:
        result.warnings.append("The live issue has too few of this model’s trained inputs.")
        return result
    if len(result.warnings) >= max(2, len(available) // 2):
        result.warnings.append("Too many inputs are outside this model’s training distribution.")
        return result
    try:
        result.value = float(model.predict(frame([values], columns))[0])
        result.supporting_features = individual(values, columns, profile, model.predict)
    except (ArithmeticError, ValueError, TypeError, KeyError):
        result.value = None
        result.warnings.append("The live features are incompatible with the validated model.")
        return result

    if not math.isfinite(result.value) or result.unit == "probability" and not 0 <= result.value <= 1:
        result.value = None
        return result
    if model.interval is not None:
        result.interval = (result.value - model.interval, result.value + model.interval)
        result.warnings.append("The historical residual interval can lose coverage when market conditions change.")
    result.status = "Available"
    result.reason = ""
    return result


class IPOPredictionService:
    def __init__(self, analysis: IPOAnalysisService, *, models=None, registry=None):
        self.analysis = analysis
        self.models = load_models(registry or ModelRegistry()) if models is None else models

    def predict_listing_gain(self, ipo_id, as_of, evidence=None):
        return self.predict(ipo_id, as_of, evidence, ("listing_classifier",))[0]

    def predict_30_day_target(self, ipo_id, as_of, evidence=None):
        return self.predict(ipo_id, as_of, evidence, ("thirty_day_classifier",))[0]

    def predict_listing_return(self, ipo_id, as_of, evidence=None):
        return self.predict(ipo_id, as_of, evidence, ("listing_regressor",))[0]

    def explain_prediction(self, ipo_id, as_of, evidence=None):
        return self.predict(ipo_id, as_of, evidence)

    def predict(self, ipo_id: str, as_of: datetime, evidence: AnalysisInputs | None = None, targets=tuple(TARGETS)):
        results = [
            PredictionResult(target=target, definition=TARGETS[target],
                             unit="percent" if target == "listing_regressor" else "probability",
                             limitations=["Models estimate the fixed 10% strategy. A price touch does not guarantee a fill."])
            for target in targets
        ]
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("Prediction as_of must include a timezone")
        ipo = self.analysis.issues.get(ipo_id)
        if ipo is None or ipo.board != "Mainboard" or demo_record(ipo_id, ipo.name):
            for result in results:
                result.warnings.append("This model workflow requires an identified, real mainboard IPO.")
            return results
        if not ipo.close_date:
            return results
        decision = cutoff(ipo.close_date)
        active = []
        for result in results:
            result.decision_cutoff = decision
            if result.target not in self.models:
                latest = ModelRegistry().status(result.target, "latest")
                if latest and latest.get("reason"):
                    result.warnings.append(latest["reason"])
                continue
            model, metadata = self.models[result.target]
            result.model_version = metadata["version"]
            result.training_size = metadata["training_size"]
            trained = datetime.fromisoformat(metadata["trained_at"])
            result.trained_at = trained
            result.validation = {key: metadata["validation"][key] for key in ("n", "brier", "pr_auc", "mae")
                                 if key in metadata["validation"]}
            if as_of < decision or as_of.astimezone(INDIA).date() != ipo.close_date:
                result.warnings.append("This final-bidding model serves on the closing date from 14:00 IST.")
            elif trained > decision:
                result.warnings.append("This model was trained after the decision cutoff.")
            elif as_of - trained > timedelta(days=365):
                result.warnings.append("This model is older than one year. Review its recent performance.")
                active.append((result, model, metadata))
            else:
                active.append((result, model, metadata))
        if not active:
            return results
        provider = self.analysis.provider
        source_ipo = ipo_at(ipo, decision)
        catalog = [point for item in self.analysis.market_catalog
                   if (point := ipo_at(item, decision)).listing_date and point.listing_date < ipo.close_date]
        if provider:
            try:
                archive = provider.saved_at("catalog", CatalogFeed, decision).data
            except (OSError, sqlite3.Error, ValueError):
                archive = None
            if archive:
                from agents.data_agent import merge_records

                catalog = [point for item in archive.records
                           if (point := ipo_at(item, decision)).listing_date and point.listing_date < ipo.close_date]
                original = next((item for item in archive.records if ipo_identity(item) == ipo_id), None)
                if original:
                    source_ipo = merge_records([original, source_ipo])[0][0] if "name" in source_ipo.sources else original
        if source_ipo.close_date != ipo.close_date or not source_ipo.sources.get("close_date"):
            for result, _, _ in active:
                result.warnings.append("The closing date could not be established at the decision cutoff.")
            return results
        analysis = IPOAnalysisService([source_ipo], provider, cross_check=self.analysis.cross_check, market_catalog=catalog)
        report = analysis.analyse_ipo(ipo_identity(source_ipo), default_strategy(), decision, evidence=evidence)
        values = features(report, catalog)
        for result, model, metadata in active:
            predict_features(result.target, values, model, metadata, result)
        return results
