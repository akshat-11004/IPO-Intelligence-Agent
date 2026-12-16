"""Personal-use daily Yahoo histories and optional Upstox V3 candles."""
from datetime import date, timedelta
from functools import lru_cache
import hashlib
import os
import time

import pandas as pd
import requests

from data_sources.models import INDIA, utc_now
from ml.config import DATA_DIR
from ml.model_registry import atomic_write


INDEXES = {"^NSEI": "Nifty 50", "^CRSLDX": "Nifty 500", "^INDIAVIX": "India VIX",
           "^NSEBANK": "Nifty Bank", "^CNXIT": "Nifty IT"}
CACHE = DATA_DIR / "checkpoints" / "prices"


@lru_cache(maxsize=1)
def yahoo_client():
    import yfinance as yf

    yf.set_tz_cache_location(str(CACHE / "yf"))
    yf.config.debug.hide_exceptions = False
    return yf


def yahoo(symbol, start, end):
    table = yahoo_client().Ticker(symbol).history(start=start.isoformat(), end=(end + timedelta(days=1)).isoformat(),
                                      interval="1d", auto_adjust=False, actions=True, timeout=10)
    table["source"] = "https://finance.yahoo.com/quote/" + symbol + "/history/"
    return table


def upstox(isin, start, end):
    url = f"https://api.upstox.com/v3/historical-candle/NSE_EQ%7C{isin}/days/1/{end}/{start}"
    response = requests.get(url, headers={"Authorization": "Bearer " + os.environ["UPSTOX_ACCESS_TOKEN"]},
                            timeout=(4, 12), allow_redirects=False)
    response.raise_for_status()
    frame = pd.DataFrame(response.json()["data"]["candles"],
                         columns=["Date", "Open", "High", "Low", "Close", "Volume", "OI"])
    frame["source"] = url
    return frame.set_index("Date")


class History:
    def __init__(self, cache=CACHE):
        self.cache = cache
        self.failures = 0
        self.paused = False
        self.cache.mkdir(parents=True, exist_ok=True)

    def read(self, symbol, start, end, isin=None):
        digest = hashlib.sha256(f"{symbol}|{start}|{isin}".encode()).hexdigest()[:24]
        path = self.cache / (digest + ".parquet")
        prior = pd.read_parquet(path) if path.exists() else pd.DataFrame()
        if not prior.empty and prior["requested_end"].max() >= end:
            return prior
        since = start if prior.empty else prior["requested_end"].max() + timedelta(days=1)
        reason = "Yahoo provider paused after errors"
        result = pd.DataFrame()
        if not self.paused:
            for attempt in range(2):
                try:
                    time.sleep(.45 * 2**attempt)
                    result = yahoo(symbol, since, end)
                    if result.empty:
                        reason = "No returned candles"
                    self.failures = 0
                    break
                except Exception as error:
                    reason = type(error).__name__
                    if "RateLimit" in reason or "429" in str(error):
                        self.paused = True
                        break
                    if "Missing" in reason or "Invalid" in reason:
                        break
                    if attempt:
                        self.failures += 1
                        self.paused = self.failures >= 3
        if result.empty and isin and os.getenv("UPSTOX_ACCESS_TOKEN"):
            try:
                result = upstox(isin, since, end)
            except (requests.RequestException, ValueError, KeyError) as exc:
                reason += f", Upstox {type(exc).__name__}"
        if result.empty:
            if prior.empty:
                raise ValueError(reason)
            return prior
        result = result.copy()
        result["date"] = pd.to_datetime(result.index).date
        result["symbol"] = symbol
        result["retrieved_at"] = utc_now()
        result["requested_end"] = end
        result = result[(result.date >= since) & (result.date <= end)]
        if result.empty or result.date.duplicated().any():
            raise ValueError("Missing or duplicate session dates")
        combined = pd.concat([prior, result], ignore_index=True).sort_values("date")
        atomic_write(path, combined.to_parquet(index=False))
        return combined


def download(records, directory=DATA_DIR):
    client = History()
    today = utc_now().astimezone(INDIA).date()
    through = today - timedelta(days=1)
    markets, prices, failures = [], [], []
    for ticker, name in INDEXES.items():
        try:
            market = client.read(ticker, date(2015, 8, 1), through)
            markets.append(market.assign(index_name=name))
            print(name, len(market), flush=True)
        except Exception as exc:
            failures.append((None, ticker, str(exc)[:160]))
    market = pd.concat(markets, ignore_index=True) if markets else pd.DataFrame(columns=["index_name", "date", "Close"])
    atomic_write(directory / "market_history.parquet", market.to_parquet(index=False))
    for number, row in enumerate(records, 1):
        day, symbol, key = row.get("listing_date"), row.get("nse_symbol"), row["ipo_id"]
        if not day or day > through or not symbol:
            failures.append((key, symbol, "Unresolved NSE symbol" if not symbol else "No completed listing session"))
            continue
        try:
            frame = client.read(symbol + ".NS", day, min(through, day + timedelta(days=29)), row.get("isin"))
            if frame.iloc[0].date != day:
                raise ValueError("First candle differs from listing date")
            prices.append(frame.assign(ipo_id=key))
        except Exception as exc:
            failures.append((key, symbol, str(exc)[:160]))
        if number % 10 == 0:
            print(f"{number}/{len(records)} issues checked, {len(prices)} histories", flush=True)
    stocks = pd.concat(prices, ignore_index=True) if prices else pd.DataFrame(
        columns=["ipo_id", "symbol", "date", "Open", "High", "Low", "Close", "Volume", "source", "retrieved_at"])
    stocks.columns = [name.lower().replace(" ", "_") for name in stocks]
    atomic_write(directory / "stock_prices.parquet", stocks.to_parquet(index=False))
    failed = pd.DataFrame(failures, columns=["ipo_id", "symbol", "reason"])
    atomic_write(directory / "failed_symbols.csv", failed.to_csv(index=False).encode())
    print(f"{len(prices)} histories, {len(failures)} skips or failures", flush=True)

