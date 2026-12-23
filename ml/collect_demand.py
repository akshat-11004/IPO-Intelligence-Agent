"""Archive only dated, pre-decision category readings from the existing provider."""

import json

from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.models import IPOFields, utc_now
from data_sources.opening_provider import disclosure
from ml.config import DATA_DIR, cutoff
from ml.model_registry import atomic_write
from services.opening import identity

ARCHIVE = DATA_DIR / "checkpoints" / "opening_demand.json"


def collect():
    rows = json.loads((DATA_DIR / "checkpoints" / "ipos-markets.json").read_bytes())["issues"]
    saved = json.loads(ARCHIVE.read_bytes()) if ARCHIVE.exists() else {}
    http = PublicHTTP()
    for row in sorted(rows, key=lambda r: r.get("close") or "", reverse=True):
        if (
            row.get("board") != "mainboard"
            or row.get("offer_type") != "ipo"
            or row.get("partly_paid")
            or not row.get("listing")
            or not row.get("open")
            or not row.get("close")
            or row["close"] < "2026-09-01"
            or row["slug"] in saved
        ):
            continue
        try:
            ipo = IPOFields(
                name=row["name"], open_date=row["open"], close_date=row["close"], listing_date=row["listing"]
            )
            at = cutoff(ipo.close_date)
            if at >= utc_now():
                continue
            data = disclosure(http, row["slug"], ipo, as_of=at)
            saved[row["slug"]] = {
                "name": identity(ipo.name),
                "listed": str(ipo.listing_date),
                "cutoff": at.isoformat(),
                "retrieved": utc_now().isoformat(),
                "rows": [x.model_dump(mode="json") for x in data.demand],
            }
            atomic_write(ARCHIVE, json.dumps(saved).encode())
        except ProviderError as e:
            if e.retry_after:
                break
        except (TypeError, ValueError, KeyError):
            continue
    print("Checked", len(saved), "with dated demand", sum(bool(x["rows"]) for x in saved.values()))


if __name__ == "__main__":
    collect()
