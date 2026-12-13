from datetime import date, datetime, timedelta
from statistics import mean, stdev

from pydantic import BaseModel, Field

from config.strategy import StrategyConfig
from data_sources.analysis_models import CATEGORIES, GMPObservation, Reference, SubscriptionObservation
from data_sources.models import INDIA, IPO


class PriceBasis(BaseModel):
    price: float
    label: str
    source: Reference


def issue_price(ipo: IPO) -> PriceBasis | None:
    for field, label in (
        ("issue_price_inr", "Final issue price"),
        ("price_band_max_inr", "Upper price band assumption"),
    ):
        value, source = getattr(ipo, field), ipo.sources.get(field)
        if value is not None and source is not None:
            return PriceBasis(price=float(value), label=label, source=Reference.from_source(source))
    return None


class GMPResult(BaseModel):
    latest: GMPObservation | None = None
    price_basis: PriceBasis | None = None
    percent: float | None = None
    implied_price: float | None = None
    averages_inr: dict[int, float | None] = Field(default_factory=dict)
    minimum_inr: float | None = None
    maximum_inr: float | None = None
    volatility_inr: float | None = None
    change_pp: float | None = None
    slope_pp_day: float | None = None
    trend: str = "Insufficient data"
    gap_to_target: float | None = None
    status: str = "Missing"
    explanation: str = "GMP observations are unavailable."
    history: list[GMPObservation] = Field(default_factory=list)


def gmp_trend(slope: float, thresholds: tuple[float, float]) -> str:
    mild, strong = thresholds
    if slope >= strong:
        return "Strongly increasing"
    if slope >= mild:
        return "Increasing"
    if slope <= -strong:
        return "Strongly decreasing"
    if slope <= -mild:
        return "Decreasing"
    return "Stable"


def analyse_gmp(observations: list[GMPObservation], basis: PriceBasis | None,
                as_of: datetime, config: StrategyConfig) -> GMPResult:
    timed = sorted(
        (item for item in observations if item.source.observed_at and item.source.known_at(as_of)),
        key=lambda item: (item.source.observed_at, item.source.retrieved_at),
    )
    daily = {item.source.observed_at.astimezone(INDIA).date(): item for item in timed}
    latest = timed[-1] if timed else next(
        (item for item in reversed(observations) if item.source.known_at(as_of)), None
    )
    if latest is None:
        return GMPResult(price_basis=basis)
    stamp = latest.source.observed_at
    status = "Time unavailable" if stamp is None else (
        "Stale" if as_of - stamp > timedelta(hours=config.freshness.gmp_hours) else "Available"
    )
    today = as_of.astimezone(INDIA).date()
    samples = {
        days: [item for day, item in daily.items() if day >= today - timedelta(days=days - 1)]
        for days in (3, 5, 7)
    }
    values = [item.value_inr for item in samples[7]]
    result = GMPResult(
        latest=latest, price_basis=basis, status=status, history=list(daily.values()),
        averages_inr={days: mean(item.value_inr for item in items) if items else None
                      for days, items in samples.items()},
        minimum_inr=min(values) if values else None, maximum_inr=max(values) if values else None,
        volatility_inr=stdev(values) if len(values) >= 2 else None,
    )
    if basis is None:
        result.explanation = "A final issue price or upper price band is needed for GMP percentage and trend."
        return result
    result.percent = latest.value_inr / basis.price * 100
    result.implied_price = basis.price + latest.value_inr
    result.gap_to_target = latest.value_inr - basis.price * config.profit_target_pct / 100
    result.explanation = f"Latest unofficial GMP is {result.percent:.2f}% using {basis.label.lower()}."
    if len(values) >= 2:
        result.change_pp = (values[-1] - values[0]) / basis.price * 100
    if len(values) >= 3:
        x = [(item.source.observed_at.astimezone(INDIA).date() - today).days for item in samples[7]]
        y = [value / basis.price * 100 for value in values]
        centre_x, centre_y = mean(x), mean(y)
        result.slope_pp_day = (
            sum((day - centre_x) * (value - centre_y) for day, value in zip(x, y, strict=True))
            / sum((day - centre_x) ** 2 for day in x)
        )
        result.trend = gmp_trend(result.slope_pp_day, config.gmp_trend_pp_per_day)
        result.explanation += (
            f" Over {x[-1] - x[0]} calendar days, {len(values)} dated observations moved"
            f" from {y[0]:.2f}% to {y[-1]:.2f}%. Fitted trend {result.slope_pp_day:+.2f} pp/day."
        )
    return result


class DailyChange(BaseModel):
    day: date
    multiple: float
    change: float | None
    growth_pct: float | None


class DemandCategory(BaseModel):
    value: float | None = None
    band: str = "Unavailable"
    status: str = "Missing"
    publication_status: str = "Unconfirmed"
    growth_pct: float | None = None
    acceleration: float | None = None
    source: Reference | None = None
    daily: list[DailyChange] = Field(default_factory=list)


class SubscriptionResult(BaseModel):
    categories: dict[str, DemandCategory] = Field(default_factory=dict)
    history: list[SubscriptionObservation] = Field(default_factory=list)
    strongest: str | None = None
    conflicts: list[str] = Field(default_factory=list)
    explanation: str = "Subscription observations are unavailable."


def demand_band(value: float, levels: tuple[float, float, float]) -> str:
    weak, strong, very_strong = levels
    if value < weak:
        return "Weak"
    if value < strong:
        return "Moderate"
    if value <= very_strong:
        return "Strong"
    return "Very strong"


def compare_observations(
    key: str, latest: SubscriptionObservation, rows: list[SubscriptionObservation],
) -> list[str]:
    matches = []
    for item in rows:
        if item is latest or item.source.name == latest.source.name:
            continue
        value = getattr(item, key)
        if value is None or item.day != latest.day:
            continue
        a, b = latest.source.observed_at, item.source.observed_at
        comparable = (latest.status == item.status == "Final" or
                      (a and b and abs(a - b) <= timedelta(minutes=10)))
        if comparable and abs(value - getattr(latest, key)) > 0.05:
            matches.append(
                f"{key.upper()}: {latest.source.name} {getattr(latest, key):g}×; {item.source.name} {value:g}×"
            )
    return list(dict.fromkeys(matches))


def analyse_subscription(rows: list[SubscriptionObservation], as_of: datetime,
                         config: StrategyConfig) -> SubscriptionResult:
    today = as_of.astimezone(INDIA).date()
    available = sorted(
        (item for item in rows if item.day <= today and item.source.known_at(as_of)),
        key=lambda item: (item.day, item.status == "Final", item.source.observed_at is not None,
                          item.source.observed_at or item.source.snapshot_at or item.source.retrieved_at),
    )
    result = SubscriptionResult(history=available)
    for key in CATEGORIES:
        present = [item for item in available if getattr(item, key) is not None]
        if not present:
            result.categories[key] = DemandCategory()
            continue
        daily = {item.day: item for item in present}
        latest = present[-1]
        value = getattr(latest, key)
        band = demand_band(value, config.subscription_thresholds.get(key, (1, 5, 20)))
        stamp = latest.source.observed_at
        if stamp is None:
            status = "Time unavailable"
        elif latest.status != "Final" and as_of - stamp > timedelta(hours=config.freshness.subscription_hours):
            status = "Stale"
        elif latest.status != "Final" and band == "Weak":
            status = "Provisional"
        else:
            status = "Available"
        changes = []
        last = None
        for day, item in daily.items():
            multiple = getattr(item, key)
            changes.append(DailyChange(
                day=day, multiple=multiple, change=multiple - last if last is not None else None,
                growth_pct=(multiple / last - 1) * 100 if last else None,
            ))
            last = multiple
        first = changes[0].multiple
        conflict = compare_observations(key, latest, present)
        result.conflicts.extend(conflict)
        result.categories[key] = DemandCategory(
            value=value, band=band, status="Conflicting" if conflict else status,
            publication_status=latest.status, source=latest.source, daily=changes,
            growth_pct=(value / first - 1) * 100 if len(changes) > 1 and first else None,
            acceleration=(changes[-1].change - changes[-2].change) if len(changes) >= 3 else None,
        )
    investors = {key: result.categories[key] for key in CATEGORIES[:3]
                 if result.categories[key].value is not None}
    result.strongest = max(investors, key=lambda key: investors[key].value) if investors else None
    if available:
        strongest = f"{result.strongest.upper()} has the highest observed multiple." if result.strongest else (
            "Category-level demand is unavailable."
        )
        overall = result.categories["overall"].daily
        direction = "Overall demand direction is unavailable."
        if len(overall) > 1:
            first, last = overall[0].multiple, overall[-1].multiple
            direction = f"Observed overall demand moved from {first:g}× to {last:g}×."
        qib = result.categories["qib"]
        institutional = (f"QIB demand is {qib.band.lower()} in the {qib.publication_status.lower()} reading."
                         if qib.value is not None else "Institutional demand is unavailable.")
        count = sum(category.status == "Available" for category in investors.values())
        result.explanation = f"{strongest} {direction} {institutional} {count} of 3 investor categories are scoreable."
    return result
