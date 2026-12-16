from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import numpy as np
from sklearn.base import clone
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, QuantileRegressor, Ridge
from sklearn.metrics import log_loss
from importlib.metadata import version
from threadpoolctl import threadpool_limits

from config.strategy import default_strategy
from ml.calibration import calibrated, calibrators, interval_radius, threshold_on_validation
from ml.config import CUTOFF_POLICY, SCHEMA_VERSION, TARGETS, TrainingConfig
from ml.dataset_builder import OUTCOME_COLUMNS, demo_record
from ml.evaluate import evaluate, loss_interval, score, slices
from ml.explainability import coefficients, feature_profile, partial_dependence, permutation, tree_shap
from ml.feature_engineering import EXPERIMENTS, FEATURES, GROUPS, INDICATORS
from ml.preprocessing import frame, pipeline
from ml.time_series_split import expanding, labelled_rows, periods


@dataclass
class FittedModel:
    pipeline: object
    classifier: bool
    calibration: str
    calibrator: object
    interval: float | None = None
    weight: float = 1.0
    baseline: float = 0.0

    def predict(self, X):
        if self.classifier:
            raw = self.pipeline.predict_proba(X)[:, 1]
        else:
            raw = self.pipeline.predict(X)
        return calibrated(blend(raw, self.weight, self.baseline), self.calibration, self.calibrator)


def blend(prediction, weight, baseline):
    return weight * prediction + (1 - weight) * baseline


def choose_weight(folds, classifier):
    # Use each fold's own historical rate or median. Prefer more shrinkage on a tie.
    scores = {}
    for weight in (.25, .5, 1.0):
        scores[weight] = [score(actual, blend(raw, weight, prior), classifier)
                          for actual, raw, prior in folds]
    weight = min(scores, key=lambda value: np.mean(scores[value]))
    return weight, scores[weight]


def code_version():
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()[:16]


def candidates(classifier, config):
    seed = config.seed
    if classifier:
        for regularization, weight in ((.01, None), (.2, None), (1, None), (1, "balanced")):
            yield "Logistic regression", LogisticRegression(C=regularization, class_weight=weight,
                                                           max_iter=500, random_state=seed)
        yield "Histogram gradient boosting", HistGradientBoostingClassifier(
            max_iter=50, max_leaf_nodes=6, min_samples_leaf=8, early_stopping=False, random_state=seed,
        )
        for depth, leaf, weight in ((3, 5, None), (6, 8, "balanced")):
            yield "Random forest", RandomForestClassifier(n_estimators=60, max_depth=depth, min_samples_leaf=leaf,
                                                          class_weight=weight, n_jobs=1, random_state=seed)
    else:
        for alpha in (.01, .1):
            yield "Median regression", QuantileRegressor(quantile=.5, alpha=alpha, solver="highs")
        for alpha in (1, 10, 100):
            yield "Ridge", Ridge(alpha=alpha)
        for depth, leaf in ((3, 5), (6, 8)):
            yield "Random forest", RandomForestRegressor(n_estimators=60, max_depth=depth, min_samples_leaf=leaf,
                                                         n_jobs=1, random_state=seed)
    if config.xgboost:
        try:
            from xgboost import XGBClassifier, XGBRegressor
        except ImportError:
            return
        constructor = XGBClassifier if classifier else XGBRegressor
        for depth, rate in ((2, .05), (3, .1)):
            yield "XGBoost", constructor(n_estimators=70, max_depth=depth, learning_rate=rate,
                                         n_jobs=1, random_state=seed, tree_method="hist")


def train(dataset, target, config=None):
    with threadpool_limits(limits=1):
        return fit_models(dataset, target, config or TrainingConfig())


def fit_models(dataset, target, config):
    classifier = target.endswith("classifier")
    label = OUTCOME_COLUMNS[target]

    def y(items):
        return np.array([getattr(item.outcomes, label) for item in items], dtype=int if classifier else float)

    metadata = {
        "target": target, "definition": TARGETS[target], "cutoff_policy": CUTOFF_POLICY,
        "schema_version": SCHEMA_VERSION, "strategy_version": default_strategy().version,
        "dataset_version": dataset.version, "code_version": code_version(),
        "training_config": config.model_dump(),
        "trained_at": datetime.now(timezone.utc).isoformat(), "eligible": False,
        "limitations": [
            "Historical evidence and feature availability can shift. A 30-day price touch does not guarantee execution.",
            "Predictions use the fixed 10% target and the same final-bidding cutoff used during training.",
            "Individual feature effects compare against typical training values. They describe model associations.",
        ],
    }
    rows = labelled_rows(dataset, target)
    metadata["usable_count"] = len(rows)
    if (dataset.schema_version != SCHEMA_VERSION or dataset.quality.get("board") != "Mainboard"
            or any(demo_record(row.ipo_id, row.company) or set(row.features) not in (
                       set(FEATURES), set(FEATURES) - set(GROUPS["recent"]))
                   for row in dataset.rows)):
        return None, metadata | {"reason": "The dataset schema, board or issue provenance is incompatible."}
    if not rows:
        return None, metadata | {"reason": "No mature outcomes with time-valid features."}
    if classifier and len(set(y(rows))) < 2:
        return None, metadata | {"reason": "Only one outcome class is available."}
    restrictions = []
    if dataset.quality.get("reconstructed"):
        restrictions.append("Historical schedules and calendar coverage require independent confirmation.")
    if len(rows) < config.min_samples:
        restrictions.append(f"Only {len(rows)} usable IPOs. Production requires {config.min_samples}.")
    if classifier and min(np.bincount(y(rows), minlength=2)) < config.min_class:
        restrictions.append("Insufficient observations per class.")

    groups = periods(rows, target, config.embargo_days)
    if target == "thirty_day_classifier" and dataset.quality.get("reconstructed"):
        # A partial history can prove a hit but cannot prove a miss. Keep the original
        # test period and all mature labels, and train/tune only on covered windows.
        covered = [[r for r in part if r.outcomes.max_return_pct is not None] for part in groups[:3]]
        metadata["partial_windows_excluded"] = {
            name: len(part) - len(full)
            for name, part, full in zip(("train", "calibration", "validation"), groups, covered)
        }
        groups = (*covered, groups[-1])
    limits = (config.min_train, config.min_calibration, config.min_validation, config.min_test)
    if any(len(items) < size or classifier and min(np.bincount(y(items), minlength=2)) < config.min_eval_class
           for items, size in zip(groups, limits)):
        restrictions.append("Production split sizes or class counts below minimum.")
    older, calibration_rows, validation, test = groups
    if not older or not validation or not test or (classifier and len(set(y(older))) < 2):
        return None, metadata | {"reason": "No feasible chronological split after label purging.",
                                 "split_sizes": list(map(len, groups))}
    fold_rows = [(a, b) for a, b in expanding(older, target, config.embargo_days)
                 if len(a) >= 8 and len(b) >= 3 and (not classifier or len(set(y(a))) == 2)]
    metadata["split_sizes"] = dict(zip(("train", "calibration", "validation", "test"), map(len, groups)))
    metadata["split_ranges"] = {
        name: [items[0].prediction_cutoff.isoformat(), items[-1].prediction_cutoff.isoformat()] if items else None
        for name, items in zip(metadata["split_sizes"], groups)
    }
    metadata["training_size"] = len(older)
    metadata["prediction_coverage"] = len(rows) / len(dataset.rows)
    if len(fold_rows) < 2:
        restrictions.append("Insufficient expanding validation folds.")
        fold_rows = fold_rows or [(older, validation)]

    def X(items, columns):
        return frame([item.features for item in items], columns)

    def raw_predict(pipe, items, columns):
        return pipe.predict_proba(X(items, columns))[:, 1] if classifier else pipe.predict(X(items, columns))

    baseline = DummyClassifier(strategy="prior") if classifier else DummyRegressor(strategy="median")
    baseline.fit(np.zeros((len(older), 1)), y(older))
    centre = np.mean if classifier else np.median
    prior = float(centre(y(older)))

    def baseline_predict(items):
        blank = np.zeros((len(items), 1))
        return baseline.predict_proba(blank)[:, 1] if classifier else baseline.predict(blank)

    trials = []
    finalists = []
    tested = {}
    for group, bundles in EXPERIMENTS.items():
        columns = [column for name in bundles for column in GROUPS[name]]
        first_training = fold_rows[0][0]
        available = X(first_training, columns).notna().sum()
        columns = [name for name in columns if available[name] >= max(1, len(first_training) // 10)
                   and (name not in INDICATORS or available[name] and
                        len({row.features[name] for row in first_training}) > 1)]
        if not set(columns) - INDICATORS:
            continue
        if tuple(columns) in tested:
            metadata.setdefault("equivalent_experiments", {})[group] = tested[tuple(columns)]
            continue
        tested[tuple(columns)] = group
        for name, estimator in candidates(classifier, config):
            forecasts = []
            for training, check in fold_rows:
                model = pipeline(clone(estimator), columns).fit(X(training, columns), y(training))
                forecasts.append((y(check), raw_predict(model, check, columns), float(centre(y(training)))))
            weight, fold_scores = choose_weight(forecasts, classifier)
            trials.append({"experiment": group, "model": name, "hyperparameters": {
                               key: None if isinstance(value, float) and np.isnan(value) else value
                               for key, value in estimator.get_params().items()
                           },
                           "model_weight": weight, "fold_losses": fold_scores,
                           "walk_forward_loss": float(np.mean(fold_scores))})
            finalists.append((trials[-1], clone(estimator), columns))
    if not finalists:
        return None, metadata | {"reason": "No experiment has enough time-valid input features."}

    # Promote one candidate per feature set and model family using only expanding folds.
    chosen = {}
    for trial, estimator, columns in sorted(finalists, key=lambda item: item[0]["walk_forward_loss"]):
        chosen.setdefault((trial["experiment"], trial["model"]), (trial, estimator, columns))

    calibrated_candidates = []
    for trial, estimator, columns in chosen.values():
        fitted = pipeline(estimator, columns).fit(X(older, columns), y(older))
        weight = trial["model_weight"]
        cal = (blend(raw_predict(fitted, calibration_rows, columns), weight, prior)
               if calibration_rows else np.array([]))
        val = blend(raw_predict(fitted, validation, columns), weight, prior)
        alternatives = [("raw" if classifier else "none", None)]
        if classifier and len(cal) >= 20 and min(np.bincount(y(calibration_rows), minlength=2)) >= 5:
            alternatives = calibrators(cal, y(calibration_rows), config.isotonic_samples)
        best = None
        for method, calibration in alternatives:
            if method == "sigmoid" and calibration.coef_[0, 0] <= 0:
                continue
            prediction = calibrated(val, method, calibration)
            loss = score(y(validation), prediction, classifier)
            if classifier and method != "raw" and log_loss(y(validation), prediction, labels=[0, 1]) > log_loss(y(validation), val, labels=[0, 1]) + .01:
                continue
            if best is None or loss < best[0] - 1e-8:
                best = (loss, method, calibration, prediction)
        loss, method, calibrator, prediction = best
        trial["validation_loss"] = loss
        trial["calibration"] = method
        trial["validation"] = evaluate(y(validation), prediction, classifier)
        trial["features"] = columns
        trial["selection_loss"] = float(np.mean([*trial["fold_losses"], loss]))
        calibrated_candidates.append((trial["selection_loss"], trial, columns, fitted, method, calibrator, prediction, cal))

    _, selection, columns, fitted, method, calibrator, val, cal = min(calibrated_candidates, key=lambda item: item[0])
    model = FittedModel(fitted, classifier, method, calibrator,
                        interval_radius(y(calibration_rows), cal) if not classifier else None,
                        weight=selection["model_weight"], baseline=prior)
    validate_y = y(validation)
    threshold, thresholds = threshold_on_validation(validate_y, val) if classifier else (.5, [])
    test_y, test_X = y(test), X(test, columns)
    predicted = model.predict(test_X)
    baseline_val, baseline_test = baseline_predict(validation), baseline_predict(test)
    val_metrics, test_metrics = evaluate(validate_y, val, classifier, threshold), evaluate(test_y, predicted, classifier, threshold)
    validation_better = score(validate_y, val, classifier) < score(validate_y, baseline_val, classifier)
    test_better = score(test_y, predicted, classifier) < score(test_y, baseline_test, classifier)
    baseline_test_metrics = evaluate(test_y, baseline_test, classifier, threshold)
    calibration_ok = not classifier or (
        test_metrics["log_loss"] <= baseline_test_metrics["log_loss"] and
        test_metrics.get("pr_auc", -1) >= baseline_test_metrics.get("pr_auc", 0)
    )
    training_X = X(older, columns)
    profile = feature_profile(training_X)
    importance = permutation(test_X, test_y, columns, profile, model.predict, classifier, config.seed)
    if not (validation_better and test_better and calibration_ok):
        restrictions.append("The locked model missed validation or test baseline gates.")
    if classifier and any(metrics["selection"]["selected_share"] in (0, 1) for metrics in (val_metrics, test_metrics)):
        restrictions.append("The selected threshold assigned every IPO in a period to one class.")
    if classifier and any((metrics["balanced_accuracy"] or 0) <= .5 for metrics in (val_metrics, test_metrics)):
        restrictions.append("Balanced accuracy did not exceed chance on both validation and test.")
    eligible = not restrictions
    libraries = {name: version(name) for name in ("numpy", "pandas", "scikit-learn", "joblib")}
    if any(trial["model"] == "XGBoost" for trial in trials):
        libraries["xgboost"] = version("xgboost")
    metadata.update(
        eligible=eligible,
        reason=" ".join(restrictions) or None, libraries=libraries,
        status="ELIGIBLE" if eligible else "EXPERIMENTAL",
        feature_types={name: str(dtype) for name, dtype in training_X.dtypes.items()},
        model_name=selection["model"], feature_experiment=selection["experiment"],
        model_weight=model.weight, historical_baseline=model.baseline, selection_loss=selection["selection_loss"],
        hyperparameters=selection["hyperparameters"], feature_schema=columns,
        search=trials, fold_sizes=[[len(a), len(b)] for a, b in fold_rows],
        calibration=method, validation=val_metrics, test=test_metrics,
        baseline_validation=evaluate(validate_y, baseline_val, classifier, threshold),
        baseline_test=baseline_test_metrics, threshold=threshold, validation_thresholds=thresholds,
        loss_interval_95=loss_interval(test_y, predicted, test, classifier, config.seed),
        test_slices=slices(test, test_y, predicted, classifier, threshold),
        feature_profile=profile, min_inference_coverage=config.min_inference_coverage,
        prediction_distribution={"mean": float(np.mean(predicted)), "sd": float(np.std(predicted))},
        coefficients=coefficients(fitted), permutation_importance=importance,
        partial_dependence=partial_dependence(training_X.tail(100), columns, importance, model.predict),
        shap=tree_shap(fitted, test_X.head(50), classifier) if config.shap else None,
        interval_radius=model.interval, short_interval_coverage=float(np.mean(np.abs(test_y - predicted) <= model.interval))
        if model.interval is not None else None,
    )
    example = max(older, key=lambda row: sum(row.features.get(name) is not None for name in columns))
    metadata["verification"] = {"input": {name: example.features[name] for name in columns},
                                "expected": float(model.predict(X([example], columns))[0])}
    return model, metadata
