from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, HttpUrl, model_validator

from data_sources.analysis_models import Reference
from data_sources.models import INDIA, Board
from ml.config import cutoff, window_end


Positive = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]
Identifier = Annotated[str, Field(min_length=1, max_length=350)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Provenance(Record):
    name: str = Field(min_length=1)
    url: HttpUrl | None = None
    observed_at: AwareDatetime
    published_at: AwareDatetime | None = None
    retrieved_at: AwareDatetime
    availability: Literal["captured", "archived_publication", "public_event"] = "captured"

    @model_validator(mode="after")
    def validate_order(self):
        if self.availability == "public_event" and not self.url:
            raise ValueError("A historical public event requires a source URL")
        if self.published_at and not self.observed_at <= self.published_at <= self.retrieved_at:
            raise ValueError("Observation, publication and retrieval must be ordered")
        if self.observed_at > self.retrieved_at:
            raise ValueError("Retrieval cannot precede observation")
        if self.availability == "archived_publication" and (self.url is None or self.published_at is None):
            raise ValueError("Archived publication requires a dated immutable source URL")
        return self

    @property
    def known(self) -> datetime:
        if self.availability == "public_event":
            return self.observed_at
        return self.published_at if self.availability == "archived_publication" else self.retrieved_at

    def calculation_source(self) -> Reference:
        # The raw record separately preserves retrieval and publication. The analysis service
        # receives the time at which this exact observation is known to have been available.
        return Reference(name=self.name, url=self.url, observed_at=self.observed_at,
                         snapshot_at=self.published_at, retrieved_at=self.known)


class Issue(Record):
    ipo_id: Identifier
    company: str = Field(min_length=1, max_length=200)
    symbol: str | None = None
    exchange: Literal["NSE", "BSE"] | None = None
    isin: Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")] | None = None
    board: Board
    open_date: date | None = None
    close_date: date
    listing_date: date | None = None
    final_issue_price: Positive | None = None
    listing_open: Positive | None = None
    inferred_sessions: list[date] | None = None
    expected_sessions: list[date] | None = None
    calendar_certified_at: AwareDatetime | None = None
    calendar_url: HttpUrl | None = None
    source: Provenance

    @model_validator(mode="after")
    def validate_issue(self):
        if self.open_date and self.open_date > self.close_date:
            raise ValueError("Opening date follows closing date")
        if self.listing_date and self.listing_date <= self.close_date:
            raise ValueError("Listing date must follow the closing date")
        if self.expected_sessions is not None:
            days = self.expected_sessions
            if (not days or days != sorted(set(days)) or not self.listing_date or days[0] != self.listing_date
                    or days[-1] > window_end(self.listing_date) or not self.calendar_certified_at or not self.calendar_url
                    or self.calendar_certified_at.astimezone(INDIA).date() <= window_end(self.listing_date)):
                raise ValueError("The complete session calendar needs its listing date, source and post-window certification")
        return self


class Observation(Record):
    ipo_id: Identifier
    kind: Literal["ipo", "gmp", "subscription", "financial", "capital", "peer", "market", "recent_listing"]
    data: dict
    source: Provenance


class Bar(Record):
    ipo_id: Identifier
    session: date
    symbol: str
    exchange: Literal["NSE", "BSE"]
    open: Positive
    high: Positive
    low: Positive
    close: Positive
    volume: int = Field(ge=0)
    price_basis: Literal["unadjusted"] = "unadjusted"
    original_share_factor: Positive
    actions_verified: bool
    source: Provenance

    @model_validator(mode="after")
    def validate_bar(self):
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Open and close must be inside the low/high range")
        if self.source.observed_at < datetime.combine(self.session, time(15, 30), INDIA):
            raise ValueError("Daily OHLCV requires an end-of-session observation")
        return self


class HistoricalInputs(Record):
    issues: list[Issue] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    bars: list[Bar] = Field(default_factory=list)
    imported_errors: list[str] = Field(default_factory=list)
    timestamp: AwareDatetime
    attempted_start: date
    origin: Literal["catalog", "verified_csv"] = "verified_csv"


class Outcomes(Record):
    listing_return_pct: FiniteFloat | None = None
    target_listing: Literal[0, 1] | None = None
    listing_known_at: AwareDatetime | None = None
    target_30_days: Literal[0, 1] | None = None
    thirty_day_known_at: AwareDatetime | None = None
    thirty_day_train_at: AwareDatetime | None = None
    max_return_pct: float | None = None
    min_return_pct: float | None = None
    first_target_day: int | None = None
    holding_close_return_pct: float | None = None
    notes: list[str] = Field(default_factory=list)


class DatasetRow(Record):
    ipo_id: Identifier
    company: str
    prediction_cutoff: AwareDatetime
    listing_date: date | None = None
    features: dict[str, float | str | None]
    outcomes: Outcomes
    evidence: list[Provenance] = Field(default_factory=list)
    market_regime: str = "Insufficient data"


class Dataset(Record):
    version: str
    schema_version: int
    rows: list[DatasetRow]
    quality: dict
    built_at: AwareDatetime
