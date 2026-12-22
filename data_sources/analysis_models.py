from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from data_sources.models import INDIA, Source

PositiveFloat = Annotated[FiniteFloat, Field(gt=0)]
NonnegativeFloat = Annotated[FiniteFloat, Field(ge=0)]
MoneyUnit = Literal["INR", "INR lakh", "INR million", "INR crore"]
Basis = Literal["Consolidated", "Standalone", "Restated as filed"]
SubscriptionKind = Literal["Ongoing", "Final", "Unconfirmed"]
UNIT_TO_CRORE = {"INR": 0.0000001, "INR lakh": 0.01, "INR million": 0.1, "INR crore": 1}
CATEGORIES = ("qib", "nii", "retail", "overall")


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reference(Source):
    def known_at(self, as_of: datetime) -> bool:
        return all(
            stamp is None or stamp <= as_of
            for stamp in (self.retrieved_at, self.observed_at, self.snapshot_at)
        )

    @classmethod
    def from_source(cls, source: Source):
        return cls.model_validate(source.model_dump())


class GMPObservation(EvidenceModel):
    value_inr: FiniteFloat
    source: Reference


class SubscriptionObservation(EvidenceModel):
    day: date
    status: SubscriptionKind
    qib: NonnegativeFloat | None = None
    nii: NonnegativeFloat | None = None
    retail: NonnegativeFloat | None = None
    overall: NonnegativeFloat | None = None
    source: Reference

    @model_validator(mode="after")
    def check_observation_day(self):
        if self.source.observed_at and self.source.observed_at.astimezone(INDIA).date() < self.day:
            raise ValueError("Subscription publication cannot predate its bidding day")
        return self


class FinancialYear(EvidenceModel):
    period_end: date
    basis: Basis
    unit: MoneyUnit
    revenue: NonnegativeFloat | None = None
    pat: FiniteFloat | None = None
    ebitda: FiniteFloat | None = None
    ebit: FiniteFloat | None = None
    operating_cash_flow: FiniteFloat | None = None
    debt: NonnegativeFloat | None = None
    equity: FiniteFloat | None = None
    assets: NonnegativeFloat | None = None
    liabilities: NonnegativeFloat | None = None
    current_liabilities: NonnegativeFloat | None = None
    cash: NonnegativeFloat | None = None
    eps_inr: FiniteFloat | None = None
    source: Reference
    verified: bool = False

    @model_validator(mode="after")
    def check_financial_publication(self):
        if self.source.observed_at and self.source.observed_at.astimezone(INDIA).date() < self.period_end:
            raise ValueError("An annual statement cannot be published before its reporting period ends")
        return self

    def in_crore(self, field: str) -> float | None:
        value = getattr(self, field)
        return value * UNIT_TO_CRORE[self.unit] if value is not None else None


class CapitalInputs(EvidenceModel):
    basis: Basis
    post_issue_diluted_shares_cr: PositiveFloat | None = None
    post_issue_equity_cr: FiniteFloat | None = None
    post_issue_diluted_eps_inr: FiniteFloat | None = None
    source: Reference


class Peer(EvidenceModel):
    company: Annotated[str, Field(min_length=1, max_length=200)]
    pe: PositiveFloat | None = None
    pb: PositiveFloat | None = None
    source: Reference


class MarketClose(EvidenceModel):
    series: Literal["Nifty 50", "Sector", "India VIX"]
    session: date
    value: PositiveFloat
    source: Reference
    index_name: str | None = None

    @model_validator(mode="after")
    def check_index_and_date(self):
        if self.series == "Sector" and not self.index_name:
            raise ValueError("Specify the sector index name")
        if self.source.observed_at and self.source.observed_at.astimezone(INDIA).date() < self.session:
            raise ValueError("A close cannot be published before its trading session")
        return self


class Disclosures(EvidenceModel):
    proceeds_clear: bool | None = None
    top_customer_pct: Annotated[FiniteFloat, Field(ge=0, le=100)] | None = None
    material_litigation: bool | None = None
    note: str | None = None
    source: Reference


class AnalysisInputs(EvidenceModel):
    gmp: list[GMPObservation] = Field(default_factory=list)
    subscription: list[SubscriptionObservation] = Field(default_factory=list)
    financials: list[FinancialYear] = Field(default_factory=list)
    capital: CapitalInputs | None = None
    peers: list[Peer] = Field(default_factory=list)
    market: list[MarketClose] = Field(default_factory=list)
    disclosures: Disclosures | None = None
    sector_index: str | None = None
    unreviewed_pdf: bool = False


def knowledge_time(source: Source) -> datetime:
    return max(stamp for stamp in (source.retrieved_at, source.observed_at, source.snapshot_at) if stamp)
