from datetime import datetime, time, timedelta
from decimal import Decimal

from data_sources.models import INDIA
from ml.config import window_end
from ml.schemas import Bar, Issue, Outcomes


def targets(issue: Issue, bars: list[Bar], as_of: datetime) -> Outcomes:
    result = Outcomes()
    if issue.final_issue_price is None or issue.source.known > as_of:
        result.notes.append("Confirmed final issue price unavailable")
        return result
    if issue.listing_date is None:
        result.notes.append("Verified listing date unavailable")
        return result
    start, end = issue.listing_date, window_end(issue.listing_date)
    by_day: dict = {}
    for bar in bars:
        if not (start <= bar.session <= end and bar.source.known <= as_of
                and bar.actions_verified and bar.exchange == issue.exchange):
            continue
        prior = by_day.get(bar.session)
        if prior and (
            prior.open, prior.high, prior.low, prior.close, prior.volume, prior.original_share_factor,
        ) != (bar.open, bar.high, bar.low, bar.close, bar.volume, bar.original_share_factor):
            return Outcomes(notes=["Conflicting OHLCV or adjustment records"])
        if not prior or prior.source.known > bar.source.known:
            by_day[bar.session] = bar
    first = by_day.get(start)
    price = issue.final_issue_price
    threshold = price * Decimal("1.10")

    def gain(level):
        return float((level / price - 1) * 100)

    if issue.listing_open and issue.source.known >= datetime.combine(start, time(9), INDIA):
        result.listing_return_pct = gain(issue.listing_open)
        result.target_listing = int(issue.listing_open >= threshold)
        result.listing_known_at = issue.source.known
    elif first and first.volume > 0 and first.original_share_factor == 1:
        result.listing_return_pct = gain(first.open)
        result.target_listing = int(first.open >= threshold)
        result.listing_known_at = max(first.source.known, issue.source.known)
    else:
        result.notes.append("Eligible listing-day opening bar unavailable")
        if first and first.original_share_factor != 1:
            return result
    traded = sorted((bar for bar in by_day.values() if bar.volume > 0), key=lambda bar: bar.session)
    hits = [bar for bar in traded if bar.high * bar.original_share_factor >= threshold]
    matured = datetime.combine(end + timedelta(days=1), time.min, INDIA)
    certified = issue.calendar_certified_at is not None and issue.calendar_certified_at <= as_of
    if certified and set(by_day) - set(issue.expected_sessions or []):
        result.notes.append("OHLCV dates conflict with the certified exchange calendar")
        return result
    complete = bool(certified and set(issue.expected_sessions or []) == set(by_day) and traded)
    if (issue.inferred_sessions and matured <= as_of and len(issue.inferred_sessions) >= 17
            and start in by_day and set(issue.inferred_sessions) == set(by_day) and len(traded) == len(by_day)):
        complete = True
        result.notes.append("Session calendar inferred from historical index sessions")
    if hits:
        result.target_30_days = 1
        result.first_target_day = (hits[0].session - start).days + 1
        result.thirty_day_known_at = max(issue.source.known, min(bar.source.known for bar in hits))
        result.thirty_day_train_at = max(matured, result.thirty_day_known_at)
    if result.target_listing == 1:
        result.target_30_days = 1
        result.first_target_day = 1
        result.thirty_day_known_at = result.listing_known_at
        result.thirty_day_train_at = max(matured, result.listing_known_at)
    if complete:
        available = max(issue.source.known, issue.calendar_certified_at or matured, *(bar.source.known for bar in by_day.values()))
        if result.target_30_days is None:
            result.target_30_days = 0
            result.thirty_day_known_at = available
            result.thirty_day_train_at = max(matured, available)
        result.max_return_pct = gain(max(bar.high * bar.original_share_factor for bar in traded))
        result.min_return_pct = gain(min(bar.low * bar.original_share_factor for bar in traded))
        result.holding_close_return_pct = gain(traded[-1].close * traded[-1].original_share_factor)
    else:
        result.notes.append("The 30-day trading window is incomplete or uncertified")
    return result
