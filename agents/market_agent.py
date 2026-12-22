"""Combine public IPO history with session-only index data, without saving private inputs."""

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from config.strategy import default_strategy
from data_sources import market_signals as feeds
from data_sources.analysis_models import Reference
from data_sources.base_provider import ProviderError
from data_sources.models import INDIA, IPO, IPOFields, utc_now
from ml.config import cutoff
from ml.feature_engineering import prior_listings
from ml.opening_market import Bundle, Tested, load_bundle
from services.market import MarketResult, analyse_market
from services.opening import Range, identity, money


@dataclass
class Context:
    at: datetime
    market: MarketResult
    features: dict
    bundle: Bundle | None
    quotes: dict = field(default_factory=dict)
    news: feeds.News | None = None
    warnings: list[str] = field(default_factory=list)
    ipo_source: Reference | None = None

    @property
    def headlines(self):
        if not self.news or not self.at - timedelta(hours=2) <= self.news.retrieved <= self.at:
            return []
        return [a for a in self.news.items if self.at - timedelta(hours=48) <= a.seen <= self.news.retrieved]

    @property
    def news_tone(self):
        directional = [a for a in self.headlines if a.tone]
        if len(directional) < 3 or len({a.key for a in directional}) < 2:
            return "Unavailable"
        score = sum(a.tone for a in directional) / len(directional)
        return "Positive" if score > 0.2 else "Negative" if score < -0.2 else "Mixed"

    @property
    def mood(self):
        nifty = self.quotes.get("Nifty 50")
        if not nifty:
            return "Unavailable"
        vix = self.quotes.get("India VIX")
        if not vix or abs(nifty.change) < 0.05:
            return "Mixed" if vix else "Unavailable"
        if nifty.change > 0 and vix.change <= 0:
            return "Positive"
        if nifty.change < 0 and vix.change >= 0:
            return "Negative"
        return "Mixed"

    def risks(self):
        risks = []
        if self.mood == "Negative":
            risks.append("The live Nifty is down and India VIX has not fallen since the previous close.")
        if self.news_tone == "Negative":
            risks.append("Recent market headlines lean negative. Check the sources for context.")
        if (
            self.mood in ("Positive", "Negative")
            and self.news_tone in ("Positive", "Negative")
            and self.news_tone != self.mood
        ):
            risks.append("Live index moves and news sentiment point in different directions.")
        vix = self.quotes.get("India VIX")
        value = vix.value if vix else self.market.vix if not self.market.vix_stale else None
        if value is not None and value >= default_strategy().market.high_volatility:
            risks.append("India VIX is elevated. The opening range may understate volatility.")
        if self.features.get("nifty_20") is not None and self.market.classification in (
            "Bearish",
            "Strongly bearish",
        ):
            risks.append("The Nifty 50 trend over the last 20 sessions is negative.")
        return risks

    def selected(self) -> Tested | None:
        if self.bundle and self.bundle.usable(self.at):
            for variant in reversed(self.bundle.variants):
                if variant.model.predict(self.features) is not None:
                    return variant
        return None

    def forecast(self, report):
        choice = self.selected()
        if (
            not choice
            or not report.price
            or not report.ipo.close_date
            or self.at > cutoff(report.ipo.close_date)
        ):
            return None
        estimates = choice.model.predict(self.features)
        returns = [Decimal(str(p)) / 100 for p in estimates]
        return Range(
            peers=[],
            basis=f"Market-wide ML estimate using {choice.model.name}.",
            returns=returns,
            prices=[money(report.price * (1 + x)) for x in returns],
        )


def recent_features(history, now):
    today = now.astimezone(INDIA).date()
    recent = {}
    for row in history:
        if not today - timedelta(days=90) <= row.listed < today or row.retrieved > now:
            continue
        key = (identity(row.name), row.listed)
        if key in recent and (recent[key] is None or recent[key].gain != row.gain):
            recent[key] = None
        else:
            recent[key] = row
    catalog = []
    refs = []
    for item in recent.values():
        if item is None:
            continue
        ref = Reference(
            name="Kredfit historical openings",
            url=item.source if item.source.startswith("https://") else None,
            retrieved_at=item.retrieved,
        )
        refs.append(ref)
        catalog.append(
            IPO.attributed(
                IPOFields(
                    name=item.name,
                    board="Mainboard",
                    listing_date=item.listed,
                    listing_gain_percent=item.gain * 100,
                ),
                ref,
            )
        )
    if not refs:
        return {}, None
    latest = max(refs, key=lambda r: r.retrieved_at)
    if now - latest.retrieved_at > timedelta(days=5):
        return {}, latest
    return prior_listings(catalog, now), latest


def build_context(history, closes, quotes, news, now, bundle):
    market = analyse_market(closes, [], now, default_strategy())
    features, source = recent_features(history, now)
    if not market.stale:
        features.update(
            nifty_5=market.returns_pct.get(5),
            nifty_20=market.returns_pct.get(20),
            volatility=market.volatility_pct,
        )
    nifty = [p for p in market.history if p.series == "Nifty 50"]
    vix = [p for p in market.history if p.series == "India VIX"]
    if nifty and vix and not market.vix_stale and nifty[-1].session == vix[-1].session:
        features["vix"] = market.vix
    if len(nifty) >= 21 and any((b.session - a.session).days > 5 for a, b in zip(nifty[-21:-1], nifty[-20:])):
        features.pop("nifty_20", None)
    current = {k: v for k, v in quotes.items() if feeds.current_quote(v, now)}
    return Context(now, market, features, bundle, current, news, ipo_source=source)


def load_context(desk, session, token=None, uploaded=None, private_news=None):
    """Caller owns session storage. Broker quotes are never in the public SQLite cache."""
    now = utc_now()
    errors = []

    def private(key, fetch, ttl):
        entry = session.get(key)
        if entry and entry[3] and now < entry[3]:
            errors.append(entry[2])
            return entry[1]
        if not entry or (now - entry[0] >= ttl) or desk.refresh:
            try:
                entry = (now, fetch(), None, None)
            except ProviderError as e:
                entry = (
                    now,
                    entry[1] if entry else None,
                    str(e),
                    now + (e.retry_after or timedelta(minutes=1)),
                )
            session[key] = entry
        if entry[2]:
            errors.append(entry[2])
        return entry[1]

    closes = uploaded or []
    quotes = {}
    news = private_news
    if desk.agent and token:
        if not closes:
            closes = private("market_daily", lambda: feeds.daily_closes(token, now), timedelta(hours=1)) or []
        if feeds.in_session(now):
            quotes = private("market_quotes", lambda: feeds.market_quotes(token), timedelta(minutes=1)) or {}
    if desk.agent and not private_news:
        try:
            response = desk.agent.load("market:gdelt", feeds.News, feeds.news, ttl=timedelta(minutes=30))
            news = response.data
            if response.message:
                errors.append("GDELT news - " + response.message)
        except (sqlite3.Error, ValueError, OSError, ProviderError):
            errors.append("GDELT news unavailable.")
    ctx = build_context(desk.history, closes, quotes, news, utc_now(), load_bundle())
    ctx.warnings = errors
    return ctx
