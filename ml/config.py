from datetime import date, datetime, time, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from config.settings import ROOT
from data_sources.models import INDIA


START_DATE = date(2021, 1, 1)
DATA_DIR = ROOT / "data" / "historical"
MODELS_DIR = ROOT / "models"
SCHEMA_VERSION = 1
CUTOFF_POLICY = "Closing date at 14:00 IST, final-bidding-stage model"
TARGETS = {
    "listing_classifier": "Opening trade on the listing date at least 10% above the final issue price",
    "thirty_day_classifier": "Any traded daily high at least 10% above issue price, listing date through day 30 inclusive",
    "listing_regressor": "Listing-day opening return as a percentage of the final issue price",
}
UNAVAILABLE = "Validated prediction unavailable due to insufficient historical evidence."


def cutoff(day: date) -> datetime:
    return datetime.combine(day, time(14), INDIA)


def window_end(listing_date: date) -> date:
    return listing_date + timedelta(days=29)


def model_dir() -> Path:
    import os

    return Path(os.getenv("IPO_MODEL_DIR", str(MODELS_DIR)))


class TrainingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    min_samples: int = Field(default=160, ge=24)
    min_class: int = Field(default=30, ge=4)
    min_train: int = Field(default=60, ge=10)
    min_calibration: int = Field(default=20, ge=4)
    min_validation: int = Field(default=20, ge=4)
    min_test: int = Field(default=25, ge=6)
    min_eval_class: int = Field(default=5, ge=2)
    min_inference_coverage: float = Field(default=.65, gt=0, le=1)
    embargo_days: int = Field(default=1, ge=0, le=30)
    isotonic_samples: int = Field(default=150, ge=20)
    seed: int = 17
    xgboost: bool = True
    shap: bool = False
