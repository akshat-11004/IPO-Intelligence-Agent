"""Public mainboard feeds. Cache only reduced, typed responses."""

import csv
import re
from decimal import Decimal, InvalidOperation

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, HttpUrl, TypeAdapter

from data_sources.analysis_models import Reference, SubscriptionObservation
from data_sources.base_provider import ProviderError
from data_sources.ipo_provider import valid_slug
from data_sources.listing_archive import published_rows
from data_sources.models import INDIA, IPO, IPOFields, Source, utc_now
from services.opening import Listing

INDEX = "https://ipos.markets/data/issues_index.json"
EXCLUDED = re.compile(r"\b(?:reit|invit|trust|fund|fpo)\b", re.IGNORECASE)


class Annual(BaseModel):
    rows: list[Listing]


def annual(http, year):
    try:
        raw, url = published_rows(year, http)
    except (KeyError, TypeError, IndexError, csv.Error) as exc:
        raise ValueError("Annual schema changed") from exc
    rows = []
    now = utc_now()
    for r in raw:
        if r.get("board") != "Mainboard" or r.get("listing_price_source") != "exchange":
            continue
        try:
            name = r["issue_name"].strip()
            if EXCLUDED.search(name):
                continue
            size = float(r.get("issue_size_cr") or 0)
            fresh = r.get("fresh_issue_cr")
            row = Listing(
                name=name,
                price=r["issue_price_inr"],
                listed=r["listing_date"],
                opening=r["listing_price_inr"],
                source=url,
                retrieved=now,
                size=size if size > 0 else None,
                fresh_share=float(fresh) / size if fresh and size and 0 <= float(fresh) <= size else None,
            )
            if row.listed.year != year or row.listed > now.astimezone(INDIA).date():
                continue
            if r.get("listing_gain_pct") and abs(row.gain * 100 - Decimal(r["listing_gain_pct"])) > Decimal(
                ".02"
            ):
                continue
            rows.append(row)
        except (ValueError, TypeError, KeyError, InvalidOperation, AttributeError):
            continue
    if not rows:
        raise ValueError("No verified mainboard openings")
    return Annual(rows=rows)


class Index(BaseModel):
    records: dict[str, IPO]
    nonmain: list[IPO] = Field(default_factory=list)


def index(http):
    data = http.get_json(INDEX)
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        raise ProviderError("Unexpected index")
    source = Source(name="ipos.markets", url=INDEX, snapshot_at=data.get("generated"), retrieved_at=utc_now())
    records, nonmain = {}, []
    for r in data["issues"]:
        if (
            not isinstance(r, dict)
            or r.get("board") not in ("mainboard", "sme")
            or r.get("offer_type") != "ipo"
            or r.get("partly_paid")
        ):
            continue
        try:
            if (
                not valid_slug(r["slug"])
                or not r.get("open")
                or not r.get("close")
                or EXCLUDED.search(r["name"])
            ):
                continue
            if r["board"] == "sme":
                nonmain.append(
                    IPO.attributed(
                        IPOFields(
                            name=r["name"],
                            board="SME",
                            symbol=r.get("symbol"),
                            open_date=r["open"],
                            close_date=r["close"],
                        ),
                        source,
                    )
                )
                continue
            band = re.findall(r"\d+(?:\.\d+)?", str(r.get("band")).replace(",", ""))
            low, high = band if len(band) == 2 else (None, None)
            fields = IPOFields(
                name=r["name"],
                board="Mainboard",
                symbol=r.get("symbol"),
                sector=r.get("sector"),
                open_date=r["open"],
                close_date=r["close"],
                listing_date=r.get("listing"),
                price_band_min_inr=low,
                price_band_max_inr=high,
                issue_size_cr=r.get("size") or None,
                issue_price_inr=r.get("price") if r.get("stage") == "post_listing" else None,
                subscription_times=r.get("sub"),
            )
            records[r["slug"]] = IPO.attributed(fields, source)
        except (KeyError, ValueError, TypeError):
            continue
    if not records and not nonmain:
        raise ValueError("Empty issue index")
    return Index(records=records, nonmain=nonmain)


class Disclosure(BaseModel):
    terms: IPO
    documents: dict[str, HttpUrl]
    demand: list[SubscriptionObservation]
    financial: dict[str, FiniteFloat]
    anchor_cr: float | None = Field(None, ge=0, allow_inf_nan=False)
    anchor_shares: int | None = Field(None, gt=0)


def disclosure(http, slug, issue, *, as_of=None):
    if not valid_slug(slug):
        raise ValueError("Invalid issue")
    url = f"https://ipos.markets/data/issue/{slug}.json"
    data = http.get_json(url)
    if (
        not isinstance(data, dict)
        or data.get("slug") != slug
        or data.get("board") != "mainboard"
        or data.get("offer_type") != "ipo"
        or data.get("open_date") != str(issue.open_date)
        or data.get("close_date") != str(issue.close_date)
    ):
        raise ValueError("Disclosure identity mismatch")
    now = utc_now()
    source = Source(
        name="ipos.markets filing summary", url=url, retrieved_at=now, snapshot_at=data.get("updated")
    )
    docs = {}
    for key, value in (data.get("documents") or {}).items():
        if value and key in {"rhp", "rhp_detail", "anchor", "anchor_detail"}:
            try:
                docs[key] = TypeAdapter(HttpUrl).validate_python(value)
            except ValueError:
                continue
    terms = IPOFields(
        name=issue.name,
        board="Mainboard",
        open_date=issue.open_date,
        close_date=issue.close_date,
        lot_size_shares=data.get("lot_size") or None,
        sector=data.get("sector"),
        industry=data.get("industry"),
        issue_size_cr=data.get("issue_size_cr") or None,
        fresh_issue_cr=data.get("fresh_issue_cr"),
        ofs_cr=data.get("ofs_cr"),
        rhp_url=docs.get("rhp") or docs.get("rhp_detail"),
    )
    observed = {}
    for snap in (data.get("subscription") or {}).get("snapshots", []):
        try:
            if not snap.get("net_offered") or not snap.get("categories"):
                continue
            stamp = TypeAdapter(AwareDatetime).validate_python(snap["as_of"])
            day = stamp.astimezone(INDIA).date()
            if not issue.open_date <= day <= issue.close_date or stamp > now or (as_of and stamp > as_of):
                continue
            fields = {}
            for name, entry in snap["categories"].items():
                category = {
                    "Qualified Institutional Buyers(QIBs)": "qib",
                    "Non Institutional Investors": "nii",
                    "Retail Individual Investors(RIIs)": "retail",
                    "QIB": "qib",
                    "NII": "nii",
                    "RII": "retail",
                }.get(name)
                if category:
                    fields[category] = entry.get("times")
            record = SubscriptionObservation(
                day=day,
                status="Ongoing",
                **fields,
                overall=snap.get("total_times"),
                source=Reference(name="ipos.markets", url=url, observed_at=stamp, retrieved_at=now),
            )
            if day not in observed or stamp > observed[day].source.observed_at:
                observed[day] = record
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    financial = {
        k: v
        for k, v in data.items()
        if k
        in {
            "fin_revenue_cr",
            "fin_pat_cr",
            "fin_eps",
            "fin_networth_cr",
            "fin_borrowings_cr",
            "fin_net_margin",
            "pe_at_issue",
        }
        and v is not None
        and data.get("rhp_parsed")
    }
    return Disclosure(
        terms=IPO.attributed(terms, source),
        documents=docs,
        demand=list(observed.values()),
        financial=financial,
        anchor_cr=data.get("anchor_cr"),
        anchor_shares=data.get("anchor_shares"),
    )
