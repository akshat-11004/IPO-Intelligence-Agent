"""Join the annual listing archive to bidding schedules and verified daily prices."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

import pandas as pd

from data_sources.historical_ipo import SCHEDULE_URL, annual_history, identity, schedule_index
from data_sources.historical_prices import download
from data_sources.models import INDIA, utc_now
from ml.config import DATA_DIR, cutoff, window_end
from ml.historical_data_collector import collect
from ml.model_registry import atomic_write
from ml.schemas import Bar, HistoricalInputs, Issue, Observation, Provenance


START = date(2016, 1, 1)
CACHE = DATA_DIR / "checkpoints"
MASTER = DATA_DIR / "ipo_master.csv"
# Public short names and legal names are joined only on the same listing day.
ALIASES = {
    "groww": "billionbrainsgarageventures", "zetwerk": "zetwerkmanufacturingbusinesses",
    "orientcables": "orientcablesindia", "sonaselection": "sonaselectionindia",
    "assetreconstructioncoindia": "assetreconstructioncompanyindia",
    "tempsensinstruments": "tempsensinstrumentsindia", "milkymist": "milkymistdairyfood",
    "shadowfax": "shadowfaxtechnologies", "capillarytechnologies": "capillarytechnologiesindia",
    "lenskart": "lenskartsolutions", "lgelectronics": "lgelectronicsindia",
    "raysofbelief": "raysofbeliefforprofitsocialenterprisefpse",
}


def merge(annual, catalog, errors):
    rows = {}
    today = utc_now().astimezone(INDIA).date()
    for (day, name), entry in annual.items():
        rows[day, name] = entry | {"ipo_id": f"kredfit:{day}:{name}", "board": "Mainboard"}
    observations = {item.ipo_id: item.data for item in catalog.observations if item.kind == "ipo"}
    for issue in catalog.issues:
        day = issue.listing_date
        if not day or day >= today or issue.board != "Mainboard" or re.search(r"\b(trust|reit|invit|fund|fpo)\b", issue.company, re.I):
            continue
        name = identity(re.sub(r"\s*\((GTMT|Kissht|Cordelia Cruises)\)", "", issue.company).replace("&", "and"))
        name = ALIASES.get(name, name)
        possible = [(d, key) for d, key in rows if key.replace("and", "") == name.replace("and", "")
                    and abs((d - day).days) <= 3]
        if len(possible) > 1:
            errors.append(f"{issue.company}: ambiguous annual identity")
            continue
        if possible and possible[0][0] != day:
            errors.append(f"{issue.company}: conflicting listing dates, price download withheld")
            continue
        key = possible[0] if possible else (day, name)
        row = rows.setdefault(key, dict(company_name=issue.company, listing_date=day, board=issue.board,
                                         source_url=str(issue.source.url), retrieved_at=issue.source.retrieved_at,
                                         observation_timestamp=issue.source.observed_at))
        if row.get("catalog_url"):
            errors.append(f"{issue.company}: duplicate catalog mapping")
            continue
        data = observations.get(issue.ipo_id, {})
        lot, high = data.get("lot_size_shares"), data.get("price_band_max_inr")
        row.update(ipo_id=issue.ipo_id, nse_symbol=issue.symbol, isin=issue.isin, ipo_open_date=issue.open_date,
                   ipo_close_date=issue.close_date, price_band_low=data.get("price_band_min_inr"),
                   price_band_high=high, lot_size=lot, catalog_url=str(issue.source.url),
                   catalog_retrieved_at=issue.source.retrieved_at,
                   minimum_investment=Decimal(high) * lot if high and lot else None)
    return sorted(rows.values(), key=lambda row: row["listing_date"], reverse=True)


def recover_schedules(records, archive, errors):
    matches = {}
    for item in archive["issues"]:
        if item.get("offer_type") != "ipo" or item.get("board") != "mainboard" or item.get("partly_paid"):
            continue
        try:
            opened, closed, listed = [date.fromisoformat(item[key]) for key in ("open", "close", "listing")]
            if not opened < closed < listed or not isinstance(item["name"], str) or not item["name"].strip():
                continue
        except (KeyError, ValueError, TypeError):
            continue
        key = listed, identity(item["name"].replace("&", "and"))
        matches.setdefault(key, []).append(item)
    for row in records:
        if row.get("ipo_close_date"):
            continue
        key = row["listing_date"], identity(row["company_name"].replace("&", "and"))
        choices = matches.get(key, [])
        if len(choices) != 1:
            continue
        item = choices[0]
        try:
            price = Decimal(str(item["price"])) if item.get("price") is not None else None
        except InvalidOperation:
            errors.append(f"{row['ipo_id']}: invalid archive price")
            continue
        if price is not None and (not price.is_finite() or price <= 0
                                  or row.get("issue_price") and price != row["issue_price"]):
            errors.append(f"{row['ipo_id']}: conflicting issue prices in schedule archive")
            continue
        symbol = item.get("symbol") or ""
        row.update(ipo_open_date=date.fromisoformat(item["open"]), ipo_close_date=date.fromisoformat(item["close"]),
                   catalog_url=SCHEDULE_URL, catalog_retrieved_at=archive["retrieved_at"],
                   nse_symbol=symbol if isinstance(symbol, str) and re.fullmatch(r"[A-Z0-9&-]{1,25}", symbol) else None)


def preserve_prebid(catalog, directory):
    """Retain public observations before the next refresh replaces the catalog."""
    if catalog.origin != "catalog":
        return
    issues = {i.ipo_id: i for i in catalog.issues if i.board == "Mainboard"
              and i.source.retrieved_at <= cutoff(i.close_date)}
    observations = []
    for item in catalog.observations:
        issue = issues.get(item.ipo_id)
        if not issue or item.source.retrieved_at > cutoff(issue.close_date):
            continue
        if item.kind == "ipo":
            terms = {key: item.data[key] for key in (
                "price_band_min_inr", "price_band_max_inr", "lot_size_shares", "minimum_application_lots",
                "issue_size_cr", "fresh_issue_cr", "ofs_cr", "sector", "industry",
            ) if key in item.data}
            if terms:
                terms.update(name=issue.company, board=issue.board)
                observations.append(item.model_copy(update={"data": terms}))
        elif item.kind == "subscription" and item.data.get("status") != "Final":
            observations.append(item)
    if observations:
        snapshot = HistoricalInputs(issues=list(issues.values()), observations=observations,
            origin="catalog", timestamp=catalog.timestamp, attempted_start=catalog.attempted_start)
        payload = snapshot.model_dump_json().encode()
        path = directory / (sha256(payload).hexdigest() + ".json")
        if not path.exists():
            atomic_write(path, payload)


def restore_prebid(raw, directory):
    current = {i.ipo_id: i for i in raw.issues}
    for path in sorted(directory.glob("*.json")):
        snapshot = HistoricalInputs.model_validate_json(path.read_bytes())
        matching = {i.ipo_id for i in snapshot.issues if i.ipo_id in current
                    and i.close_date == current[i.ipo_id].close_date
                    and identity(i.company) == identity(current[i.ipo_id].company)}
        raw.observations.extend(item for item in snapshot.observations if item.ipo_id in matching
                                and item.source.retrieved_at <= cutoff(current[item.ipo_id].close_date))


def collect_all(resume=False):
    errors = []
    checkpoint = CACHE / "catalog.json"
    saved = checkpoint if checkpoint.exists() else DATA_DIR / "raw.json"
    catalog = HistoricalInputs(timestamp=utc_now(), attempted_start=START)
    if saved.exists():
        prior = HistoricalInputs.model_validate_json(saved.read_bytes())
        if prior.origin == "catalog":
            catalog = prior
            preserve_prebid(prior, CACHE / "prebid")
    if not resume or not catalog.issues:
        try:
            catalog, counts = collect(START, details=2)
            print(counts, flush=True)
            preserve_prebid(catalog, CACHE / "prebid")
            atomic_write(checkpoint, catalog.model_dump_json().encode())
        except Exception as exc:
            errors.append(f"Catalog failed, using available cache: {type(exc).__name__}")
    annual, messages = annual_history()
    errors.extend(messages)
    records = merge(annual, catalog, errors)
    recover_schedules(records, schedule_index(), errors)
    if not records:
        raise ValueError("No catalog or annual history available. Use --input with verified CSVs.")
    mapping = DATA_DIR / "symbols.csv"
    if mapping.exists():
        symbols = pd.read_csv(mapping, dtype=str, keep_default_na=False).set_index("ipo_id").to_dict("index")
        for row in records:
            override = symbols.get(row["ipo_id"], {})
            for key in ("nse_symbol", "isin", "bse_symbol"):
                if override.get(key):
                    row[key] = override[key].strip().upper()
    master = pd.DataFrame(records)
    for column in ("bse_symbol", "sector", "industry", "qib_subscription", "nii_subscription",
                   "retail_subscription", "isin", "issue_price", "listing_open", "ipo_close_date", "nse_symbol"):
        if column not in master:
            master[column] = None
    atomic_write(MASTER, master.to_csv(index=False).encode("utf-8-sig"))
    atomic_write(CACHE / "audit.json", json.dumps(errors).encode())
    print(f"{len(records)} mainboard issues in master", flush=True)
    download(records)


def event(name, url, day, retrieval):
    # End-of-day availability bound for an already public trade or historical close.
    return Provenance(name=name, url=url, observed_at=datetime.combine(day, time(23, 59), INDIA),
                      retrieved_at=retrieval, availability="public_event")


def verified_bars(row, prices, errors):
    if prices.empty or not row.get("listing_open"):
        return []
    if prices.iloc[0].date != row["listing_date"] or prices.date.duplicated().any():
        errors.append(f"{row['ipo_id']}: inconsistent listing session")
        return []
    # Yahoo OHLC can already be split-adjusted even with auto_adjust disabled.
    # Do not infer ratios or apply a second adjustment to these histories.
    if (abs(float(prices.iloc[0].open) - float(row["listing_open"])) > .011
            or prices.get("stock_splits", pd.Series(dtype=float)).fillna(0).ne(0).any()):
        errors.append(f"{row['ipo_id']}: opening basis or corporate action needs verification")
        return []
    bars = []
    for item in prices.itertuples():
        try:
            if item.volume <= 0 or item.symbol != row["nse_symbol"] + ".NS":
                raise ValueError
            values = {key: round(float(getattr(item, key)), 2) for key in ("open", "high", "low", "close")}
            bars.append(Bar(ipo_id=row["ipo_id"], symbol=item.symbol, exchange="NSE", session=item.date,
                            volume=item.volume, **values, original_share_factor=1, actions_verified=True,
                            source=event("Daily traded prices", item.source, item.date, item.retrieved_at)))
        except (ValueError, TypeError):
            errors.append(f"{row['ipo_id']}: invalid candle on {item.date}")
    return bars


def prepare_inputs():
    raw = HistoricalInputs(timestamp=utc_now(), attempted_start=START, origin="catalog",
                           imported_errors=json.loads((CACHE / "audit.json").read_bytes()))
    master = pd.read_csv(MASTER, dtype=str, keep_default_na=False)
    stocks = pd.read_parquet(DATA_DIR / "stock_prices.parquet")
    by_id = dict(tuple(stocks.groupby("ipo_id"))) if len(stocks) else {}
    market = pd.read_parquet(DATA_DIR / "market_history.parquet")
    sessions = set(market.loc[market.Close > 0, "date"])
    today = raw.timestamp.astimezone(INDIA).date()
    for row in master.to_dict("records"):
        day = row["listing_date"] = date.fromisoformat(row["listing_date"])
        price, opening = row.get("issue_price"), row.get("listing_open")
        source = event("IPO agent by Kredfit", row["source_url"], day, row["retrieved_at"]) if price else None
        if price and opening:
            gain = (Decimal(opening) / Decimal(price) - 1) * 100
            raw.observations.append(Observation(ipo_id="*", kind="recent_listing", source=source,
                data=dict(name=row["company_name"], board="Mainboard", listing_date=str(day),
                          listing_gain_percent=str(gain))))
        if not row.get("ipo_close_date"):
            continue
        issue_id = row["ipo_id"]
        schedule = dict(name=row["company_name"], board="Mainboard", close_date=row["ipo_close_date"])
        if row.get("ipo_open_date"):
            schedule["open_date"] = row["ipo_open_date"]
        # Only the dated bidding schedule is reconstructed. Later catalog terms have no release timestamps.
        if row.get("ipo_open_date") and row["ipo_open_date"] < row["ipo_close_date"]:
            raw.observations.append(Observation(ipo_id=issue_id, kind="ipo", data=schedule,
                source=event("ipos.markets schedule" if row["catalog_url"] == SCHEDULE_URL else "The IPO List bidding schedule", row["catalog_url"],
                             date.fromisoformat(row["ipo_open_date"]), row["catalog_retrieved_at"])))
        bars = verified_bars(row, by_id.get(issue_id, pd.DataFrame()), raw.imported_errors)
        raw.bars.extend(bars)
        end = window_end(day)
        dates = sorted(d for d in sessions if day <= d <= end)
        # Require full coverage of a conservative union of traded index sessions.
        observed = {bar.session for bar in bars}
        complete = (today > end and len(dates) >= 17 and set(dates) == observed and day in observed
                    and max(sessions) >= end and all((b-a).days <= 5 for a,b in zip(dates, dates[1:])))
        raw.issues.append(Issue(ipo_id=issue_id, company=row["company_name"], board="Mainboard",
            open_date=row.get("ipo_open_date") or None, close_date=row["ipo_close_date"], listing_date=day,
            final_issue_price=price or None, listing_open=opening or None, exchange="NSE",
            symbol=row.get("nse_symbol") or None, isin=row.get("isin") or None,
            source=source or Provenance(name="The IPO List", url=row["catalog_url"],
                observed_at=row["observation_timestamp"], retrieved_at=row["catalog_retrieved_at"]),
            inferred_sessions=dates if complete else None))
    if raw.issues:
        earliest = min(item.close_date for item in raw.issues) - timedelta(days=120)
        for item in market.itertuples():
            if (item.index_name in {"Nifty 50", "India VIX"} and earliest <= item.date < today and item.Close > 0):
                raw.observations.append(Observation(ipo_id="*", kind="market",
                    data=dict(series=item.index_name, session=str(item.date), value=item.Close),
                    source=event("Yahoo Finance via yfinance", item.source, item.date, item.retrieved_at)))
    restore_prebid(raw, CACHE / "prebid")
    return raw, master

