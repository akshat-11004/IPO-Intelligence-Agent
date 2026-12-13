from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, model_validator


NonNegative = Annotated[Decimal, Field(ge=0)]
Positive = Annotated[Decimal, Field(gt=0)]
Board = Literal["Mainboard", "SME", "SSE"]
INDIA = ZoneInfo("Asia/Kolkata")


class Source(BaseModel):
    name: str
    url: HttpUrl | None = None
    retrieved_at: AwareDatetime
    observed_at: AwareDatetime | None = None
    snapshot_at: AwareDatetime | None = None
    page: Annotated[int, Field(ge=1)] | None = None

    def freshness(self, now: datetime, max_age: timedelta) -> str:
        stamp = self.observed_at or self.snapshot_at
        if stamp is None:
            return "Observation time unavailable"
        if stamp > now:
            return "Source timestamp is in the future"
        status = "Stale" if now - stamp > max_age else "Recent"
        return f"{status} {'observation' if self.observed_at else 'snapshot'}"


class IPOFields(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    symbol: str | None = Field(default=None, max_length=40)
    board: Board | None = None
    industry: str | None = None
    sector: str | None = None
    open_date: date | None = None
    close_date: date | None = None
    allotment_date: date | None = None
    listing_date: date | None = None
    price_band_min_inr: Positive | None = None
    price_band_max_inr: Positive | None = None
    issue_price_inr: Positive | None = None
    lot_size_shares: Annotated[int, Field(gt=0)] | None = None
    minimum_application_lots: Annotated[int, Field(gt=0)] | None = None
    issue_size_cr: Positive | None = None
    fresh_issue_cr: NonNegative | None = None
    ofs_cr: NonNegative | None = None
    registrar: str | None = None
    rhp_url: HttpUrl | None = None
    subscription_times: NonNegative | None = None
    qib_times: NonNegative | None = None
    nii_times: NonNegative | None = None
    retail_times: NonNegative | None = None
    gmp_inr: Annotated[Decimal, Field(allow_inf_nan=False)] | None = None
    listing_gain_percent: Annotated[Decimal, Field(allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def check_ranges(self):
        dates = [value for value in (
            self.open_date, self.close_date, self.allotment_date, self.listing_date
        ) if value is not None]
        if dates != sorted(dates):
            raise ValueError("Issue dates must follow opening, closing, allotment, listing order")
        if (
            self.price_band_min_inr is not None and self.price_band_max_inr is not None
            and self.price_band_min_inr > self.price_band_max_inr
        ):
            raise ValueError("The lower price must be at or below the upper price")
        return self

    @property
    def lot_estimate_inr(self) -> Decimal | None:
        if self.lot_size_shares is None:
            return None
        price = self.issue_price_inr or self.price_band_max_inr
        return price * self.lot_size_shares if price is not None else None


class IPO(IPOFields):
    slug: str | None = None
    sources: dict[str, Source]

    def status(self, today: date) -> str:
        if self.listing_date and self.listing_date <= today:
            return "Listed"
        if self.close_date and self.close_date < today:
            return "Closed"
        if self.open_date and self.open_date > today:
            return "Upcoming"
        if self.open_date and self.close_date and self.open_date <= today <= self.close_date:
            return "Open"
        return "Dates unavailable"

    @classmethod
    def attributed(cls, fields: IPOFields, source: Source, slug: str | None = None):
        values = fields.model_dump(exclude_none=True, include=set(IPOFields.model_fields))
        return cls(**values, slug=slug, sources=dict.fromkeys(values, source))


class DailySubscription(BaseModel):
    date: date
    total_times: NonNegative | None = None
    retail_times: NonNegative | None = None
    qib_times: NonNegative | None = None
    nii_times: NonNegative | None = None


class IPODetail(BaseModel):
    ipo: IPO
    subscription_by_day: list[DailySubscription]
    subscription_source: Source
    documents: dict[str, HttpUrl]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
