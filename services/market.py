from datetime import datetime, time, timedelta
from statistics import mean, median, stdev

from pydantic import BaseModel, Field

from config.strategy import StrategyConfig
from data_sources.analysis_models import MarketClose, Reference
from data_sources.models import INDIA, IPO
from services.fundamentals import growth


MARKET_CLOSE = time(15, 30)


class MarketResult(BaseModel):
    returns_pct: dict[int, float | None] = Field(default_factory=dict)
    moving_averages: dict[int, float | None] = Field(default_factory=dict)
    volatility_pct: float | None = None
    sector_index: str | None = None
    sector_return_pct: float | None = None
    sector_stale: bool = False
    vix: float | None = None
    vix_stale: bool = False
    ipo_median_pct: float | None = None
    ipo_at_least_10_pct: float | None = None
    ipo_sample_size: int = 0
    classification: str = "Insufficient data"
    stale: bool = False
    source: Reference | None = None
    sector_source: Reference | None = None
    vix_source: Reference | None = None
    ipo_sources: list[Reference] = Field(default_factory=list)
    history: list[MarketClose] = Field(default_factory=list)
    explanation: str = "At least 21 Nifty 50 closing observations are needed."


def market_regime(return_pct: float, config: StrategyConfig) -> str:
    thresholds = config.market
    if return_pct >= thresholds.strongly_bullish_return:
        return "Strongly bullish"
    if return_pct >= thresholds.bullish_return:
        return "Bullish"
    if return_pct <= -thresholds.strongly_bearish_return:
        return "Strongly bearish"
    if return_pct <= -thresholds.bearish_return:
        return "Bearish"
    return "Neutral"


def session_return(rows: list[MarketClose], length: int) -> float | None:
    return growth(rows[-1].value, rows[-length - 1].value) if len(rows) > length else None


def analyse_market(closes: list[MarketClose], catalog: list[IPO], as_of: datetime,
                   config: StrategyConfig, sector_index: str | None = None) -> MarketResult:
    local = as_of.astimezone(INDIA)
    result = MarketResult(sector_index=sector_index)
    available = sorted(
        (item for item in closes if item.source.known_at(as_of)
         and datetime.combine(item.session, MARKET_CLOSE, INDIA) <= as_of),
        key=lambda item: (item.session, item.source.observed_at or item.source.retrieved_at,
                          item.source.retrieved_at),
    )

    def series(name: str, index_name: str | None = None) -> list[MarketClose]:
        by_date = {item.session: item for item in available if item.series == name
                   and (index_name is None or item.index_name.casefold() == index_name.casefold())}
        return list(by_date.values())

    def stale(rows: list[MarketClose]) -> bool:
        return (local.date() - rows[-1].session).days > config.freshness.market_days

    nifty, vix = series("Nifty 50"), series("India VIX")
    sector = series("Sector", result.sector_index) if result.sector_index else []
    result.history = nifty + sector + vix
    for length in (5, 20, 60):
        result.returns_pct[length] = session_return(nifty, length)
    for length in (20, 50):
        result.moving_averages[length] = mean(item.value for item in nifty[-length:]) if len(nifty) >= length else None
    if nifty:
        result.source = nifty[-1].source
        result.stale = stale(nifty)
        change = result.returns_pct[20]
        if change is not None:
            returns = [today.value / previous.value - 1 for previous, today in zip(nifty[-21:], nifty[-20:])]
            result.volatility_pct = stdev(returns) * 252**0.5 * 100
            if not result.stale:
                result.classification = market_regime(change, config)
            freshness = " The latest market close is stale." if result.stale else ""
            result.explanation = f"Nifty 50 changed {change:+.2f}% over 20 observed trading sessions.{freshness}"
    if sector:
        result.sector_source = sector[-1].source
        result.sector_stale = stale(sector)
        result.sector_return_pct = session_return(sector, 20)
    if vix:
        result.vix, result.vix_source = vix[-1].value, vix[-1].source
        result.vix_stale = stale(vix)
    recent = {}
    start = local.date() - timedelta(days=config.market.recent_ipo_days)
    for ipo in catalog:
        gain_source = ipo.sources.get("listing_gain_percent")
        inputs = [gain_source, ipo.sources.get("listing_date"), ipo.sources.get("board")]
        if (ipo.board == "Mainboard" and ipo.listing_date and start <= ipo.listing_date <= local.date()
                and ipo.listing_gain_percent is not None
                and all(source and Reference.from_source(source).known_at(as_of) for source in inputs)):
            recent[ipo.slug or (ipo.name.casefold(), ipo.listing_date)] = (float(ipo.listing_gain_percent), gain_source)
    result.ipo_sample_size = len(recent)
    if recent:
        result.ipo_sources = [Reference.from_source(source) for _, source in recent.values()]
    if len(recent) >= config.market.minimum_recent_ipos:
        gains = [gain for gain, _ in recent.values()]
        result.ipo_median_pct = median(gains)
        result.ipo_at_least_10_pct = sum(gain >= 10 for gain in gains) / len(gains) * 100
    return result
