"""Bounded, read-only feeds for Indian market context. No issuer or user query is sent."""

import csv
import io
import re
from datetime import UTC, datetime, time, timedelta
from urllib.parse import quote, urlencode

import requests
from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, HttpUrl

from data_sources.analysis_models import MarketClose, Reference
from data_sources.base_provider import USER_AGENT, ProviderError, retry_delay
from data_sources.models import INDIA, utc_now
from services.market import MARKET_CLOSE

UPSTOX = "https://api.upstox.com"
INDICES = {"NSE_INDEX|Nifty 50": "Nifty 50", "NSE_INDEX|India VIX": "India VIX"}
QUOTES = UPSTOX + "/v2/market-quote/quotes"
NEWS = "https://api.gdeltproject.org/api/v2/doc/doc?" + urlencode(
    {
        "query": "(Nifty OR Sensex) sourcelang:english",
        "mode": "artlist",
        "timespan": "48h",
        "sort": "DateDesc",
        "maxrecords": 75,
        "format": "json",
    }
)


class Quote(BaseModel):
    index: str
    value: FiniteFloat = Field(gt=0)
    previous: FiniteFloat = Field(gt=0)
    source: Reference

    @property
    def change(self):
        return (self.value / self.previous - 1) * 100


class Headline(BaseModel):
    seen: AwareDatetime
    url: HttpUrl
    tone: int = Field(ge=-1, le=1)
    key: str


class News(BaseModel):
    items: list[Headline]
    source: str = "GDELT"
    retrieved: AwareDatetime


def get(url, token=None):
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if token:
        if not isinstance(token, str) or not url.startswith(UPSTOX + "/"):
            raise ProviderError("Untrusted quote provider.")
        headers["Authorization"] = "Bearer " + token
    try:
        with requests.get(url, headers=headers, allow_redirects=False, timeout=(3, 8)) as response:
            if response.status_code == 429:
                raise ProviderError(
                    "Rate limited. Try again later.", retry_delay(response.headers.get("Retry-After"))
                )
            if token and response.status_code in (401, 403):
                raise ProviderError("Upstox token rejected. Check its expiry and permissions.")
            if response.status_code != 200:
                raise ProviderError(f"Feed returned HTTP {response.status_code}.")
            data = response.json()
            if isinstance(data, dict):
                return data
    except (ValueError, requests.RequestException, UnicodeError):
        pass
    raise ProviderError("Feed unavailable or invalid. Try again later.", timedelta(minutes=15))


def daily_closes(token, now):
    today = now.astimezone(INDIA).date()
    # Intraday snapshots never substitute for a completed daily close.
    end = today - timedelta(days=1)
    rows = []
    for key, name in INDICES.items():
        url = f"{UPSTOX}/v3/historical-candle/{quote(key, safe='')}/days/1/{end}/{end - timedelta(days=100)}"
        raw = get(url, token)
        fetched = utc_now()
        try:
            seen = set()
            for candle in raw["data"]["candles"]:
                stamp = datetime.fromisoformat(candle[0])
                if stamp.tzinfo is None:
                    raise ValueError
                session = stamp.astimezone(INDIA).date()
                if session > end or session in seen:
                    raise ValueError
                seen.add(session)
                source = Reference(
                    name="Upstox daily close",
                    url=url,
                    retrieved_at=fetched,
                    observed_at=datetime.combine(session, MARKET_CLOSE, INDIA),
                )
                rows.append(MarketClose(series=name, session=session, value=candle[4], source=source))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            raise ProviderError("Unexpected Upstox candle data.") from None
    return rows


def market_quotes(token):
    data = get(QUOTES + "?instrument_key=" + quote(",".join(INDICES), safe=""), token)
    now = utc_now()
    quotes = {}
    try:
        for item in data["data"].values():
            key = item.get("instrument_token")
            if key not in INDICES:
                continue
            name = INDICES[key]
            stamp = str(item["timestamp"])
            at = (
                datetime.fromtimestamp(int(stamp) / 1000, UTC)
                if stamp.isdigit()
                else datetime.fromisoformat(stamp)
            )
            if at.tzinfo is None:
                raise ValueError
            last = float(item["last_price"])
            reference = Reference(name="Upstox market snapshot", url=QUOTES, retrieved_at=now, observed_at=at)
            quotes[name] = Quote(
                index=name, value=last, previous=last - float(item["net_change"]), source=reference
            )
        if not quotes:
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        raise ProviderError("Unexpected Upstox quote data.") from None
    return quotes


def in_session(now):
    local = now.astimezone(INDIA)
    return local.weekday() < 5 and time(9, 15) <= local.time() <= MARKET_CLOSE


def current_quote(q, now):
    return bool(
        q
        and in_session(now)
        and q.source.observed_at
        and q.source.known_at(now)
        and now - q.source.observed_at <= timedelta(minutes=5)
    )


UP = re.compile(
    r"\b(?:gain(?:s|ed)?|ris(?:e|es|ing)|rose|rall(?:y|ies|ied)|surge[ds]?|higher|jump(?:s|ed)?|rebound[sed]*|bullish|advance[ds]?)\b"
)
DOWN = re.compile(
    r"\b(?:fall(?:s|ing)?|fell|drop(?:s|ped)?|slide[sd]?|slump(?:s|ed)?|lower|loss(?:es)?|tumble[ds]?|bearish|plunge[sd]?|decline[sd]?|crash(?:es|ed)?)\b"
)


def parse_news(articles, now):
    if not isinstance(articles, list):
        raise ProviderError("Unexpected news data.")
    items = []
    urls = set()
    titles = set()
    for a in articles[:75]:
        try:
            stamp = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            if not now - timedelta(hours=48) <= stamp <= now:
                continue
            if a["language"].lower() != "english":
                continue
            title = " ".join(re.findall(r"[a-z0-9]+", a["title"].lower()))
            if not re.search(r"\b(?:nifty|sensex)\b", title) or title in titles:
                continue
            url = HttpUrl(a["url"])
            if url.scheme != "https" or url.username or url.password or str(url) in urls:
                continue
            # A headline containing both directions or a negation is inconclusive.
            tone = int(bool(UP.search(title))) - int(bool(DOWN.search(title)))
            if re.search(r"\b(?:not|never|may|could|might|expected|will)\b", title) or "?" in a["title"]:
                tone = 0
            titles.add(title)
            urls.add(str(url))
            items.append(Headline(seen=stamp, url=url, tone=tone, key=str(url.host)))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return News(items=items, retrieved=now)


def news_csv(raw, now):
    """Keep private, timestamped English headline evidence in the current session."""
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        if set(reader.fieldnames or []) != {"title", "url", "published_at"}:
            raise ValueError
        articles = []
        for row in reader:
            stamp = datetime.fromisoformat(row["published_at"])
            if not stamp.tzinfo or len(articles) >= 75:
                raise ValueError
            articles.append(
                {
                    "language": "English",
                    "title": row["title"],
                    "url": row["url"],
                    "seendate": stamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"),
                }
            )
        parsed = parse_news(articles, now)
        if not parsed.items:
            raise ValueError
        parsed.source = "Private news CSV"
        return parsed
    except (csv.Error, ValueError, TypeError, KeyError):
        raise ValueError(
            "Use up to 75 recent English headlines with title, url and timezone-aware published_at columns."
        ) from None


def news():
    raw = get(NEWS)
    return parse_news(raw.get("articles"), utc_now())
