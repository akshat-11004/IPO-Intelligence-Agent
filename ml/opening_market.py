"""Data-only quantile regression for the opening return. No pickle at inference."""

from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    model_validator,
)

from ml.config import model_dir

RECENT = ("prior_ipo_count", "prior_ipo_median", "prior_ipo_hit_rate", "prior_ipo_spread")
MARKET = (*RECENT, "nifty_5", "nifty_20", "volatility", "vix")
FEATURES = {"Recent IPOs": RECENT, "Nifty + VIX": MARKET}


class Scores(BaseModel):
    tested: int = Field(ge=1)
    losses: int = Field(ge=0)
    losses_identified: int = Field(ge=0)
    predicted_gains: int = Field(ge=0)
    start: date
    end: date
    mae: FiniteFloat = Field(ge=0)
    direction: FiniteFloat = Field(ge=0, le=100)
    coverage: FiniteFloat = Field(ge=0, le=100)
    baseline_mae: FiniteFloat = Field(ge=0)
    baseline_direction: FiniteFloat = Field(ge=0, le=100)


class Quantiles(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["Recent IPOs", "Nifty + VIX"]
    weights: list[list[FiniteFloat]]
    trained: int = Field(ge=100)

    @model_validator(mode="after")
    def check_dimensions(self):
        if len(self.weights) != 3 or any(len(w) != len(FEATURES[self.name]) + 1 for w in self.weights):
            raise ValueError("Unexpected quantile dimensions")
        return self

    def predict(self, features):
        x = [features.get(k) for k in FEATURES[self.name]]
        if any(v is None for v in x):
            return None
        # Rearrange crossed quantiles and enforce the economic lower bound.
        return sorted(
            max(-100.0, sum(a * b for a, b in zip(w, [1.0, *x], strict=True))) for w in self.weights
        )


class Tested(BaseModel):
    model: Quantiles
    scores: Scores


class Bundle(BaseModel):
    version: Literal[1]
    trained_at: AwareDatetime
    dataset_at: AwareDatetime
    latest_label: AwareDatetime
    variants: list[Tested] = Field(min_length=1, max_length=2)

    def usable(self, at: datetime):
        return (
            self.latest_label <= self.dataset_at <= self.trained_at <= at
            and at - self.latest_label <= timedelta(days=120)
        )


def model_path():
    return model_dir() / "opening_market.json"


def load_bundle():
    try:
        return Bundle.model_validate_json(model_path().read_bytes())
    except (ValueError, OSError):
        return None
