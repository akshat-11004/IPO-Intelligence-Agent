from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from agents.ipo_analysis import IPOAnalysisReport
from config.strategy import StrategyConfig
from data_sources.models import Source


class Intent(StrEnum):
    LIST_OPEN_IPOS = "LIST_OPEN_IPOS"
    LIST_UPCOMING_IPOS = "LIST_UPCOMING_IPOS"
    LIST_RECENT_IPOS = "LIST_RECENT_IPOS"
    IPO_DETAILS = "IPO_DETAILS"
    FULL_ANALYSIS = "FULL_ANALYSIS"
    GMP_ANALYSIS = "GMP_ANALYSIS"
    SUBSCRIPTION_ANALYSIS = "SUBSCRIPTION_ANALYSIS"
    FINANCIAL_ANALYSIS = "FINANCIAL_ANALYSIS"
    VALUATION_ANALYSIS = "VALUATION_ANALYSIS"
    MARKET_ANALYSIS = "MARKET_ANALYSIS"
    RISK_ANALYSIS = "RISK_ANALYSIS"
    SUITABILITY_SCORE = "SUITABILITY_SCORE"
    COMPARE_IPOS = "COMPARE_IPOS"
    RANK_IPOS = "RANK_IPOS"
    EXIT_CALCULATOR = "EXIT_CALCULATOR"
    PROFIT_CALCULATOR = "PROFIT_CALCULATOR"
    EXPLAIN_SCORE = "EXPLAIN_SCORE"
    UPDATE_STRATEGY = "UPDATE_STRATEGY"
    SHOW_STRATEGY = "SHOW_STRATEGY"
    REFRESH_DATA = "REFRESH_DATA"
    HELP = "HELP"
    UNKNOWN = "UNKNOWN"
    PREDICTION = "PREDICTION"
    MODEL_PERFORMANCE = "MODEL_PERFORMANCE"
    HISTORICAL_SUCCESS = "HISTORICAL_SUCCESS"
    DATASET_QUALITY = "DATASET_QUALITY"
    GENERAL_QUESTION = "GENERAL_QUESTION"
    LIVE_PRICE = "LIVE_PRICE"


BoardPreference = Literal["Mainboard", "SME", "Mainboard and SME"]
RiskTolerance = Literal["Low", "Moderate", "High"]
Price = Annotated[Decimal, Field(gt=0, le=10_000_000, max_digits=12, decimal_places=4)]
Count = Annotated[int, Field(ge=1, le=10_000_000)]


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrategyChange(Inputs):
    profit_target_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    holding_days: Annotated[int, Field(ge=1, le=365)] | None = None
    risk_tolerance: RiskTolerance | None = None
    preferred_board: BoardPreference | None = None

    def apply(self, strategy: StrategyConfig) -> StrategyConfig:
        return StrategyConfig.model_validate(strategy.model_dump() | self.model_dump(exclude_none=True))


class Parameters(Inputs):
    board: BoardPreference | None = None
    start: date | None = None
    end: date | None = None
    issue_price: Decimal | None = None
    sale_price: Decimal | None = None
    shares: int | None = None
    lots: int | None = None
    listing_date: date | None = None
    profit_target_pct: float | None = None
    holding_days: int | None = None
    risk_tolerance: RiskTolerance | None = None
    min_subscription: Decimal | None = None
    subscription_category: Literal["qib", "nii", "retail", "overall"] = "overall"
    min_gmp: Decimal | None = None
    min_gmp_rupees: Decimal | None = None
    top: int | None = None
    timing: Literal["Open", "Upcoming", "Listed"] | None = None
    break_even: bool = False
    deadline: bool = False
    net_return: bool = False
    hypothetical: bool = False
    ml_tool: str | None = None
    ml_ranked: bool = False


class Classification(BaseModel):
    intents: list[Intent]
    issue_ids: list[str] = Field(default_factory=list)
    full_analysis_ids: list[str] = Field(default_factory=list)
    ambiguous: list[str] = Field(default_factory=list)
    parameters: Parameters = Field(default_factory=Parameters)
    matching_strength: Literal["clear", "contextual", "unclear"] = "clear"
    clarification_required: bool = False


class Step(BaseModel):
    id: str
    tool: str
    arguments: dict = Field(default_factory=dict)
    dependencies: tuple[str, ...] = ()
    display: bool = True


class Trace(BaseModel):
    step_id: str
    tool: str
    status: Literal["ok", "cached", "failed", "timed out", "skipped"]
    duration_ms: int = 0
    error: str | None = None


Cell = str | int | float | bool | None


class Table(BaseModel):
    title: str
    rows: list[dict[str, Cell]]


class Chart(BaseModel):
    title: str
    kind: Literal["line", "bar"]
    x: list[str]
    series: dict[str, list[float | None]]

    @model_validator(mode="after")
    def matching_axes(self):
        if any(len(values) != len(self.x) for values in self.series.values()):
            raise ValueError("Each chart series requires one value per category.")
        return self


class AgentResponse(BaseModel):
    text: str
    query_id: str
    classification: Classification
    referenced_ipos: list[str] = Field(default_factory=list)
    analyses: list[IPOAnalysisReport] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    observation_times: list[datetime] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    risk_warnings: list[str] = Field(default_factory=list)
    plan: list[Step] = Field(default_factory=list)
    trace: list[Trace] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    updated_strategy: StrategyConfig | None = None
    mode: str = "Rule-based"

    @computed_field
    @property
    def executed_tools(self) -> list[str]:
        return list(dict.fromkeys(item.tool for item in self.trace if item.status not in {"skipped", "cached"}))
