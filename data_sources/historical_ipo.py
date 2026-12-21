"""CC BY 4.0 annual IPO statistics from IPO agent by Kredfit."""
import csv
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.listing_archive import published_rows
from data_sources.models import INDIA, utc_now
from ml.config import DATA_DIR
from ml.model_registry import atomic_write


def identity(name):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(?:limited|ltd|private|pvt)\b", "", name.casefold()))


SCHEDULE_URL = "https://ipos.markets/data/issues_index.json"


def schedule_index(cache=DATA_DIR / "checkpoints"):
    """Use only dated bidding terms and identifiers from the ipos.markets issue index."""
    path = cache / "ipos-markets.json"
    prior = json.loads(path.read_bytes()) if path.exists() else None
    today = utc_now().astimezone(INDIA).date().isoformat()
    if prior and prior["date"] == today:
        return prior
    try:
        response = PublicHTTP().get_json(SCHEDULE_URL)
        issues = response["issues"]
        if not isinstance(issues, list) or not issues or not all(
            isinstance(row, dict) and "name" in row and "slug" in row for row in issues
        ):
            raise ValueError("Unexpected issue index schema")
        result = dict(issues=issues, date=today, retrieved_at=utc_now().isoformat())
        atomic_write(path, json.dumps(result).encode())
        return result
    except (ProviderError, ValueError, KeyError, TypeError) as error:
        print(f"ipos.markets schedule refresh unavailable: {error}", flush=True)
        return prior or {"issues": []}


def annual_rows(year, http, cache, today):
    path = cache / f"kredfit-{year}.json"
    prior = json.loads(path.read_bytes()) if path.exists() else None
    if prior and (year < today.year or prior["date"] == str(today)):
        return prior
    try:
        rows, homepage = published_rows(year, http)
        result = dict(rows=rows, date=str(today), url=homepage, retrieved_at=utc_now().isoformat())
        atomic_write(path, json.dumps(result).encode())
        return result
    except (ProviderError, KeyError, ValueError, TypeError, csv.Error):
        if prior:
            print(f"{year}: using last successful annual snapshot", flush=True)
            return prior
        raise


def annual_history(start=2016, cache=DATA_DIR / "checkpoints"):
    http = PublicHTTP()
    today = utc_now().astimezone(INDIA).date()
    records, errors = {}, []
    for year in range(today.year, start - 1, -1):
        try:
            data = annual_rows(year, http, cache, today)
        except (ProviderError, KeyError, ValueError, TypeError, csv.Error) as exc:
            errors.append(f"Kredfit {year}: {exc}")
            print(errors[-1], flush=True)
            continue
        print(f"Kredfit {year}: {len(data['rows'])} records before filtering", flush=True)
        for row in data["rows"]:
            name = row["issue_name"].strip()
            if row["board"] != "Mainboard" or re.search(r"\b(trust|reit|invit|fund|fpo)\b", name, re.I):
                continue
            try:
                day = date.fromisoformat(row["listing_date"])
                price = Decimal(row["issue_price_inr"]) if row["issue_price_inr"] else None
                opening = Decimal(row["listing_price_inr"]) if row["listing_price_inr"] else None
                if not name or day.year != year or day > today or any(
                    value is not None and (not value.is_finite() or value <= 0) for value in (price, opening)
                ):
                    raise ValueError
                if opening and price and row["listing_gain_pct"]:
                    if abs((opening / price - 1) * 100 - Decimal(row["listing_gain_pct"])) > Decimal("0.02"):
                        opening = None
                        errors.append(f"{name}: gain conflicts with opening price")
                if row["listing_price_source"] != "exchange":
                    opening = None
                key = (day, identity(name))
                if key in records:
                    errors.append(f"{name}: duplicate annual issue")
                    continue
                records[key] = dict(company_name=name, listing_date=day, issue_price=price, listing_open=opening,
                                    issue_size_cr=row["issue_size_cr"], fresh_issue_cr=row["fresh_issue_cr"],
                                    ofs_cr=row["offer_for_sale_cr"], overall_subscription=row["subscription_times"],
                                    source_url=data["url"], observation_timestamp=day.isoformat(),
                                    retrieved_at=datetime.fromisoformat(data["retrieved_at"]))
            except (ValueError, InvalidOperation, TypeError):
                errors.append(f"{name}: invalid annual entry")
    return records, errors

