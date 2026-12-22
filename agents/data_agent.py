import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import RLock
from typing import Generic, TypeVar

from pydantic import BaseModel

from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.ipo_provider import CatalogFeed, IPOListProvider
from data_sources.models import IPO, IPODetail, utc_now
from data_sources.subscription_provider import IPOMarketsProvider, SubscriptionSnapshot
from database.repository import PublicCache

T = TypeVar("T", bound=BaseModel)
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeedResult(Generic[T]):
    data: T | None
    fetched_at: datetime | None
    message: str | None = None


class DataAgent:
    def __init__(self, cache: PublicCache, refresh_minutes: int = 60):
        self.cache = cache
        self.ttl = timedelta(minutes=refresh_minutes)
        http = PublicHTTP()
        self.catalog_provider = IPOListProvider(http)
        self.subscription_provider = IPOMarketsProvider(http)
        self.lock = RLock()
        # A slow prospectus download must not block unrelated dashboard requests.
        self.filing_lock = RLock()

    def catalog(self, force: bool = False) -> FeedResult[CatalogFeed]:
        return self.load("catalog", CatalogFeed, self.catalog_provider.catalog, force)

    def detail(self, slug: str, force=False) -> FeedResult[IPODetail]:
        return self.load(f"detail:{slug}", IPODetail, lambda: self.catalog_provider.detail(slug), force)

    def subscription(self, symbol: str, board: str, force=False) -> FeedResult[SubscriptionSnapshot]:
        return self.load(
            f"subscription:{symbol.upper()}:{board}", SubscriptionSnapshot,
            lambda: self.subscription_provider.subscription(symbol, board), force,
        )

    def detail_at(self, slug: str, as_of: datetime) -> FeedResult[IPODetail]:
        return self.saved_at(f"detail:{slug}", IPODetail, as_of)

    def subscription_at(self, symbol: str, board: str, as_of: datetime) -> FeedResult[SubscriptionSnapshot]:
        return self.saved_at(f"subscription:{symbol.upper()}:{board}", SubscriptionSnapshot, as_of)

    def saved_at(self, key: str, model: type[T], as_of: datetime) -> FeedResult[T]:
        entry = self.cache.at(key, as_of)
        LOGGER.info("ipo_archive_lookup", extra={"feed": key.split(":", 1)[0], "cache_hit": entry is not None})
        if entry is None:
            return FeedResult(None, None)
        payload, fetched_at = entry
        return FeedResult(model.model_validate_json(payload), fetched_at)

    def load(self, key: str, model: type[T], fetch: Callable[[], T], force=False, *, ttl=None) -> FeedResult[T]:
        with self.filing_lock if key.startswith("sebi:") else self.lock:
            feed = key.split(":", 1)[0]
            now = utc_now()
            cached = self.cache.get(key)
            cached_data = None
            if cached and cached.payload is not None:
                try:
                    cached_data = model.model_validate_json(cached.payload)
                except ValueError:
                    pass
            if cached:
                paused = cached.retry_at is not None and now < cached.retry_at
                too_soon = now - cached.attempted_at < timedelta(minutes=2)
                fresh = cached_data is not None and cached.fetched_at and now - cached.fetched_at < (ttl or self.ttl)
                if paused or too_soon or (fresh and not force and cached.error is None):
                    LOGGER.info("ipo_cache_lookup", extra={"feed": feed, "cache_hit": cached_data is not None})
                    message = cached.error
                    if force and (paused or too_soon) and message is None:
                        message = "The provider was checked within the last two minutes."
                    return FeedResult(cached_data, cached.fetched_at if cached_data else None, message)
            LOGGER.info("ipo_cache_lookup", extra={"feed": feed, "cache_hit": False})
            try:
                data = fetch()
            except (ProviderError, ValueError) as exc:
                LOGGER.info("ipo_provider_failure", extra={"feed": feed, "error_type": type(exc).__name__})
                now = utc_now()
                message = str(exc) if isinstance(exc, ProviderError) else "The provider schema failed validation."
                delay = exc.retry_after if isinstance(exc, ProviderError) else None
                self.cache.fail(key, now, message, now + delay if delay is not None else None)
                return FeedResult(cached_data, cached.fetched_at if cached_data and cached else None, message)
            now = utc_now()
            self.cache.save(key, data.model_dump_json(), now)
            return FeedResult(data, now)


def issue_keys(ipo: IPO) -> list[tuple]:
    keys = [("slug", ipo.slug)] if ipo.slug else []
    if ipo.board and ipo.open_date:
        keys.append(("name", " ".join(ipo.name.casefold().split()), ipo.board, ipo.open_date))
        if ipo.symbol:
            keys.append(("symbol", ipo.symbol.casefold(), ipo.board, ipo.open_date))
    return keys


def merge_records(records: list[IPO]) -> tuple[list[IPO], int]:
    """Apply later supplied non-null fields to confidently matched issues."""
    merged: list[IPO] = []
    keys: dict[tuple, set[int]] = {}
    duplicates = 0
    for item in records:
        candidates = set().union(*(keys.get(key, set()) for key in issue_keys(item)))
        combined = item
        if len(candidates) == 1:
            index = next(iter(candidates))
            previous = merged[index]
            updates = item.model_dump(exclude_none=True, exclude={"sources", "slug"})
            try:
                combined = IPO.model_validate({
                    **previous.model_dump(), **updates, "slug": item.slug or previous.slug,
                    "sources": previous.sources | item.sources,
                })
            except ValueError:
                candidates.clear()
        if len(candidates) == 1:
            merged[index] = combined
            duplicates += 1
        else:
            index = len(merged)
            merged.append(combined)
        for key in issue_keys(combined):
            keys.setdefault(key, set()).add(index)
    return merged, duplicates
