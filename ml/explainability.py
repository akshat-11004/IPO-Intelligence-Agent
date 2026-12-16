import numpy as np

from ml.evaluate import score
from ml.feature_engineering import CATEGORICAL
from ml.preprocessing import frame


def feature_profile(table):
    result = {}
    for column, series in table.items():
        observed = series.dropna()
        if observed.empty:
            continue
        if column in CATEGORICAL:
            result[column] = {"typical": str(observed.mode().iloc[0]), "categories": sorted(map(str, observed.unique()))}
        else:
            result[column] = {"typical": float(observed.median()), "low": float(observed.min()),
                              "high": float(observed.max())}
        result[column]["missing_fraction"] = float(series.isna().mean())
    return result


def classify_drift(values, profile):
    warnings = []
    for name, stats in profile.items():
        value = values.get(name)
        if value is None:
            continue
        if "categories" in stats and value not in stats["categories"]:
            warnings.append(f"{name} has a category outside this model’s training sample")
        if "low" in stats and not stats["low"] <= value <= stats["high"]:
            warnings.append(f"{name} is outside this model’s training range")
    return warnings


def individual(values, columns, profile, predict):
    active = [column for column in columns if column in profile and values.get(column) is not None]
    if not active:
        return []
    examples = [dict(values)]
    examples.extend(dict(values) | {name: profile[name]["typical"]} for name in active)
    scores = predict(frame(examples, columns))
    changes = [{"feature": name, "observed": values[name], "reference": profile[name]["typical"],
                "change_vs_reference": float(scores[0] - value)} for name, value in zip(active, scores[1:])]
    return sorted(changes, key=lambda item: -abs(item["change_vs_reference"]))[:8]


def permutation(X, y, columns, profile, predict, classifier, seed):
    rng = np.random.default_rng(seed)
    base = score(y, predict(X), classifier)
    terms = {}
    for name in columns:
        if name not in profile or X[name].nunique() < 2:
            continue
        losses = []
        for _ in range(2):
            overridden = X.copy()
            overridden[name] = rng.permutation(overridden[name].to_numpy())
            losses.append(score(y, predict(overridden), classifier) - base)
        terms[name] = float(np.mean(losses))
    return dict(sorted(terms.items(), key=lambda item: -item[1]))


def coefficients(pipeline):
    estimator = pipeline.named_steps["model"]
    if not hasattr(estimator, "coef_"):
        return {}
    names = pipeline.named_steps["preprocess"].get_feature_names_out()
    return dict(sorted(zip(names, estimator.coef_.ravel().tolist()), key=lambda pair: -abs(pair[1]))[:30])


def partial_dependence(training, columns, importance, predict):
    curves = {}
    for name in (key for key in importance if key not in CATEGORICAL and training[key].nunique() >= 8):
        points = np.unique(training[name].dropna().quantile(np.linspace(.1, .9, 9)))
        curves[name] = {"values": points.tolist(), "mean_prediction": [
            float(np.mean(predict(training.assign(**{name: point})[columns]))) for point in points
        ]}
        if len(curves) == 3:
            break
    return curves


def tree_shap(pipeline, examples, classifier):
    estimator = pipeline.named_steps["model"]
    if not hasattr(estimator, "feature_importances_"):
        return {"status": "The chosen estimator is not a supported tree model."}
    try:
        import shap

        transform = pipeline.named_steps["preprocess"]
        values = np.asarray(shap.TreeExplainer(estimator)(transform.transform(examples)).values)
        if classifier and values.ndim == 3:
            values = values[:, :, 1]
        scores = np.mean(np.abs(values), axis=0).tolist()
        by_feature = zip(transform.get_feature_names_out(), scores)
        return {"mean_absolute": dict(sorted(by_feature, key=lambda item: -item[1])[:20]),
                "scale": "Native tree output before probability calibration"}
    except Exception as error:
        return {"status": f"Optional SHAP calculation unavailable ({type(error).__name__})."}
