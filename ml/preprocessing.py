import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, OneToOneFeatureMixin, TransformerMixin
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from ml.feature_engineering import CATEGORICAL


class TailClipper(OneToOneFeatureMixin, TransformerMixin, BaseEstimator):
    """Clip numerics to limits estimated from the fit partition."""

    def fit(self, X, y=None):
        self.n_features_in_ = X.shape[1]
        self.low_, self.high_ = np.quantile(X, [.01, .99], axis=0)
        binary = np.all((X == 0) | (X == 1), axis=0)
        self.low_[binary], self.high_[binary] = 0, 1
        return self

    def transform(self, X):
        return np.clip(X, self.low_, self.high_)


def frame(rows, columns):
    table = pd.DataFrame(rows, columns=columns)
    for name in columns:
        if name in CATEGORICAL:
            table[name] = table[name].astype(object).where(table[name].notna(), np.nan)
        else:
            table[name] = pd.to_numeric(table[name], errors="raise").astype(float)
    return table


def pipeline(estimator, columns):
    numeric = [name for name in columns if name not in CATEGORICAL]
    category = [name for name in columns if name in CATEGORICAL]
    transformers = [
        ("numeric", Pipeline([
            ("impute", SimpleImputer(strategy="median", keep_empty_features=True, add_indicator=True)),
            ("clip", TailClipper()), ("scale", StandardScaler()),
        ]), numeric),
        ("category", Pipeline([
            ("impute", SimpleImputer(strategy="constant", fill_value="Missing", keep_empty_features=True)),
            ("encode", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]), category),
    ]
    return Pipeline([("preprocess", ColumnTransformer(transformers)), ("model", estimator)])
