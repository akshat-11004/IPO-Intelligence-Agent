"""Historical mainboard opening scenarios. All prices are rupees per share."""

import calendar
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    PositiveInt,
)

from data_sources.models import INDIA, Positive


def identity(name):
    return re.sub(
        r"[^a-z0-9]", "", re.sub(r"\b(limited|ltd|pvt|private)\b", "", name.casefold().replace("&", "and"))
    )


class Rules(BaseModel):
    months: int = Field(24, ge=1, le=60)
    minimum: int = Field(8, ge=2, le=100)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=1)
    price: Positive
    sector: str | None = None
    industry: str | None = None
    profitable: bool | None = None
    growth: FiniteFloat | None = None
    pe: float | None = Field(None, gt=0)
    qib: float | None = Field(None, ge=0)
    size: float | None = Field(None, gt=0)
    fresh_share: float | None = Field(None, ge=0, le=1)


class Listing(Profile):
    listed: date
    opening: Positive
    source: str
    retrieved: AwareDatetime
    decision: AwareDatetime | None = None
    published: AwareDatetime | None = None

    @property
    def gain(self):
        return (self.opening - self.price) / self.price


class Range(BaseModel):
    peers: list[Listing]
    basis: str
    returns: list[Decimal] = Field(default_factory=list)
    prices: list[Decimal] = Field(default_factory=list)


def money(value):
    return Decimal(value).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def percentile(ordered, quarter):
    position = Decimal(len(ordered) - 1) * quarter / 4
    index = int(position)
    return ordered[index] + (ordered[min(index + 1, len(ordered) - 1)] - ordered[index]) * (position - index)


def similarities(target, row):
    # Completed issue sizes and share prices are historical listing facts. Optional
    # operating and bidding data need evidence available before that issue's decision.
    matches = []
    if target.size and row.size:
        if not 0.5 <= row.size / target.size <= 2:
            return None
        matches.append("offer size")
    if target.fresh_share is not None and row.fresh_share is not None:
        if abs(target.fresh_share - row.fresh_share) > 0.25:
            return None
        matches.append("fresh issue share")
    if (
        row.published
        and row.decision
        and row.published <= row.decision
        and row.decision.astimezone(INDIA).date() < row.listed
    ):
        for key, similar in (
            ("industry", lambda a, b: a.casefold() == b.casefold()),
            ("sector", lambda a, b: a.casefold() == b.casefold()),
            ("profitable", lambda a, b: a == b),
            ("growth", lambda a, b: abs(a - b) <= 10),
            ("pe", lambda a, b: 0.75 <= a / b <= 1.25),
            ("qib", lambda a, b: (a < 1, a < 5, a < 20) == (b < 1, b < 5, b < 20)),
        ):
            a, b = getattr(target, key), getattr(row, key)
            if a is not None and b is not None:
                if not similar(a, b):
                    return None
                matches.append(key)
    return matches


def estimate(target: Profile, history: list[Listing], cutoff: datetime, rules: Rules) -> Range:
    day = cutoff.astimezone(INDIA).date()
    year, month = divmod(day.year * 12 + day.month - 1 - rules.months, 12)
    start = date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))
    unique = {}
    for row in history:
        key = identity(row.name)
        if not key or key == identity(target.name) or not start <= row.listed < day:
            continue
        pair = key, row.listed
        if pair in unique and unique[pair] != row:
            prior = unique[pair]
            if not prior or (prior.opening, prior.price) != (row.opening, row.price):
                unique[pair] = None
            elif (
                row.published
                and row.decision
                and row.published <= row.decision
                and row.decision.astimezone(INDIA).date() < row.listed
            ):
                # A dated filing can enrich an exchange pair without counting it twice.
                attrs = {
                    k: getattr(row, k)
                    for k in ("sector", "industry", "profitable", "growth", "pe", "qib")
                    if getattr(row, k) is not None
                }
                if attrs and (not prior.published or row.published >= prior.published):
                    unique[pair] = prior.model_copy(
                        update={
                            **attrs,
                            "published": row.published,
                            "decision": row.decision,
                            "source": prior.source + " + " + row.source,
                        }
                    )
            continue
        unique[pair] = row
    candidates = []
    for row in unique.values():
        if row and target.price / 2 <= row.price <= target.price * 2:
            matches = similarities(target, row)
            if matches is not None:
                candidates.append((row, matches))
    richer = [(row, keys) for row, keys in candidates if keys]
    selected = richer if len(richer) >= rules.minimum else candidates
    labels = sorted({key for _, keys in selected for key in keys})
    basis = "Mainboard IPOs priced from half to twice the issue price"
    if labels:
        basis += ". Additional checks where documented include " + ", ".join(labels)
    if len(richer) < len(selected):
        basis += ". Broad comparison includes price-only matches"
    peers = sorted([r for r, _ in selected], key=lambda r: r.listed, reverse=True)
    result = Range(peers=peers, basis=basis + ".")
    if len(peers) >= rules.minimum:
        ordered = sorted(row.gain for row in peers)
        result.returns = [percentile(ordered, i) for i in (1, 2, 3)]
        result.prices = [money(target.price * (1 + gain)) for gain in result.returns]
    return result


class Position(BaseModel):
    price: Positive
    shares: PositiveInt
    lots: int = Field(1, ge=1, le=100000)

    @property
    def investment(self):
        return money(self.price * self.shares * self.lots)

    def pnl(self, opening):
        value = Decimal(str(opening))
        if not value.is_finite() or value < 0:
            raise ValueError("Enter a nonnegative opening price.")
        return money((value - self.price) * self.shares * self.lots)


def assess(financials, pe, peer_pe, peer_debt):
    years = financials.years
    notes, risks = [], []
    rating = "Insufficient information"
    if pe is not None and peer_pe and pe > 1.25 * peer_pe:
        risks.append("P/E is more than 25% above the peer median.")
    if years:
        last = years[-1]
        if last.debt_equity is not None and peer_debt and last.debt_equity > 1.5 * median(peer_debt):
            risks.append("Debt relative to equity exceeds 1.5 times the peer median.")
        profits = [y.amounts_cr["pat"] for y in years]
        if any(y.pat_growth is not None and y.pat_growth >= 100 for y in years):
            risks.append("Profit at least doubled in one year. Check whether the increase is sustainable.")
        if any(
            getattr(last, field) is not None and getattr(last, field) < 0
            for field in ("revenue_growth", "pat_growth")
        ):
            risks.append("Revenue or profit fell in the latest year.")
        if last.amounts_cr["operating_cash_flow"] is not None and last.amounts_cr["operating_cash_flow"] < 0:
            risks.append("Cash flow from operations was negative.")
        if profits[-1] is not None and profits[-1] < 0:
            risks.append("The latest year showed a net loss.")
        if financials.stale:
            risks.append("Annual financial statements are stale.")
        elif (
            len(years) == 3
            and all(p is not None for p in profits)
            and all(y.revenue_growth is not None for y in years[1:])
        ):
            rising = all(y.revenue_growth > 0 for y in years[1:])
            if rising:
                notes.append("Revenue grew in both years.")
            if min(profits) > 0:
                notes.append("Profitable in all three years.")
            if profits[-1] <= 0 or (last.revenue_growth < 0 and profits[-1] < profits[-2]):
                rating = "Weak"
            elif (
                min(profits) > 0
                and rising
                and profits[-1] >= profits[-2]
                and (last.amounts_cr["operating_cash_flow"] or 0) > 0
                and not risks
            ):
                rating = "Strong"
            else:
                rating = "Moderate"
    return rating, notes, risks
