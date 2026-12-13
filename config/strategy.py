import hashlib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator


Percent = Annotated[FiniteFloat, Field(ge=0, le=100)]
Positive = Annotated[FiniteFloat, Field(gt=0)]
Nonnegative = Annotated[FiniteFloat, Field(ge=0)]
HoldingDays = Annotated[int, Field(ge=1, le=365)]
FACTORS = (
    "gmp_percent", "gmp_trend", "qib", "nii", "retail", "valuation", "financials", "market",
)


class SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def check_order(values: tuple[float, ...], label: str):
    if any(low >= high for low, high in zip(values, values[1:])):
        raise ValueError(f"{label} must be strictly increasing")


class FinancialThresholds(SettingsModel):
    min_revenue_growth: FiniteFloat
    min_pat_growth: FiniteFloat
    min_net_margin: FiniteFloat
    max_debt_equity: Positive
    min_roe: FiniteFloat
    min_roce: FiniteFloat
    min_customer_share: Percent
    high_ofs_share: Percent
    min_fresh_share: Percent


class MarketThresholds(SettingsModel):
    bearish_return: Positive
    strongly_bearish_return: Positive
    bullish_return: Positive
    strongly_bullish_return: Positive
    high_volatility: Positive
    weak_sector_return: FiniteFloat
    weak_ipo_median: FiniteFloat
    recent_ipo_days: Annotated[int, Field(ge=1, le=365)]
    minimum_recent_ipos: Annotated[int, Field(ge=1, le=100)]

    @model_validator(mode="after")
    def validate_ranges(self):
        check_order((self.bearish_return, self.strongly_bearish_return), "Bearish thresholds")
        check_order((self.bullish_return, self.strongly_bullish_return), "Bullish thresholds")
        return self


class Freshness(SettingsModel):
    gmp_hours: Annotated[int, Field(ge=1, le=720)]
    subscription_hours: Annotated[int, Field(ge=1, le=720)]
    market_days: Annotated[int, Field(ge=1, le=30)]
    financial_days: Annotated[int, Field(ge=1, le=1825)]
    valuation_days: Annotated[int, Field(ge=1, le=365)]


class StrategyConfig(SettingsModel):
    schema_version: Annotated[int, Field(ge=1, le=1)]
    profit_target_pct: Percent
    holding_days: HoldingDays
    stop_loss_pct: Annotated[FiniteFloat, Field(gt=0, lt=100)] | None
    fixed_charges_inr: Nonnegative
    sell_fee_pct: Annotated[FiniteFloat, Field(ge=0, lt=100)]
    tax_pct: Annotated[FiniteFloat, Field(ge=0, lt=100)]
    desired_net_return_pct: Percent
    weights: dict[str, Percent]
    minimum_coverage: Percent
    fit_thresholds: tuple[Percent, Percent, Percent]
    gmp_percent_thresholds: tuple[Positive, Positive, Positive, Positive]
    gmp_trend_pp_per_day: tuple[Positive, Positive]
    subscription_thresholds: dict[str, tuple[Positive, Positive, Positive]]
    valuation_thresholds: tuple[Positive, Positive]
    financial: FinancialThresholds
    market: MarketThresholds
    freshness: Freshness
    preferred_board: Literal["Mainboard", "SME", "Mainboard and SME"] = "Mainboard"
    risk_tolerance: Literal["Low", "Moderate", "High"] = "Moderate"

    @model_validator(mode="after")
    def validate_thresholds(self):
        if set(self.weights) != set(FACTORS) or abs(sum(self.weights.values()) - 100) > 1e-8:
            raise ValueError("Provide all eight factor weights with a total of 100")
        if set(self.subscription_thresholds) != {"qib", "nii", "retail"}:
            raise ValueError("Provide QIB, NII and retail thresholds")
        for label, values in {
            "Fit thresholds": self.fit_thresholds,
            "GMP percentage thresholds": self.gmp_percent_thresholds,
            "GMP trend thresholds": self.gmp_trend_pp_per_day,
            "Valuation premium thresholds": self.valuation_thresholds,
            **self.subscription_thresholds,
        }.items():
            check_order(values, label)
        return self

    @property
    def version(self) -> str:
        import json

        data = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(data.encode()).hexdigest()[:12]


def default_strategy() -> StrategyConfig:
    return StrategyConfig.model_validate_json(Path(__file__).with_name("strategy.json").read_bytes())
