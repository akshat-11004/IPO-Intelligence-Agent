import csv
import io
import json
from pathlib import Path

from pydantic import ValidationError

from agents.data_agent import DataAgent
from agents.ipo_analysis import ipo_identity
from config.settings import cache_path, refresh_minutes
from data_sources.analysis_provider import published_detail
from data_sources.ipo_provider import NAME
from data_sources.models import INDIA, utc_now
from database.repository import PublicCache
from ml.config import START_DATE, cutoff
from ml.schemas import Bar, HistoricalInputs, Issue, Observation, Provenance


TABLES = {"issues": Issue, "observations": Observation, "bars": Bar}
SOURCE_COLUMNS = ["source_" + key for key in Provenance.model_fields]
JSON_COLUMNS = {"expected_sessions", "data"}


def header(table):
    return [key for key in TABLES[table].model_fields if key != "source"] + SOURCE_COLUMNS


def read_csv_files(files: dict[str, bytes], *, as_of=None) -> HistoricalInputs:
    data = HistoricalInputs(timestamp=as_of or utc_now(), attempted_start=START_DATE)
    for table, raw in files.items():
        records = getattr(data, table)
        try:
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
            keys = reader.fieldnames
            if not keys or len(set(keys)) != len(keys) or set(keys) - set(header(table)):
                raise ValueError("The CSV header does not match the template")
            for row in reader:
                try:
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError("Column count does not match the header")
                    values = {key: value.strip() for key, value in row.items() if value.strip()}
                    source = {key.removeprefix("source_"): values.pop(key) for key in SOURCE_COLUMNS if key in values}
                    if source.get("availability") == "public_event" or values.get("inferred_sessions"):
                        raise ValueError("Use captured or archived_publication for CSV evidence")
                    for key in JSON_COLUMNS & values.keys():
                        values[key] = json.loads(values[key])
                    records.append(TABLES[table].model_validate(values | {"source": source}))
                except ValidationError as error:
                    fields = ", ".join(".".join(map(str, item["loc"])) or "row" for item in error.errors())
                    data.imported_errors.append(f"{table}.csv line {reader.line_num}: invalid {fields}")
                except ValueError as error:
                    data.imported_errors.append(f"{table}.csv line {reader.line_num}: {error}")
        except (ValueError, csv.Error) as error:
            data.imported_errors.append(f"{table}.csv: {error}")
    return data


def import_folder(path: Path) -> HistoricalInputs:
    if not (path / "issues.csv").is_file():
        raise ValueError("The input directory needs issues.csv")
    return read_csv_files({table: (path / f"{table}.csv").read_bytes() for table in TABLES
                           if (path / f"{table}.csv").is_file()})


def collect(start=START_DATE, *, provider=None, details=0) -> tuple[HistoricalInputs, dict]:
    provider = provider or DataAgent(PublicCache(cache_path()), refresh_minutes())
    response = provider.catalog(force=True)
    if response.data is None:
        raise ValueError(response.message or "The IPO catalog is unavailable.")
    data = HistoricalInputs(timestamp=utc_now(), attempted_start=start, origin="catalog")
    counts = {"catalog_validated": len(response.data.records), "catalog_invalid": response.data.skipped,
              "status": response.message, "named_sources": [NAME], "skipped_missing_dates_or_board": 0,
              "detail_requests": 0, "detail_rows": 0, "detail_failures": 0}
    current = data.timestamp.astimezone(INDIA).date()
    selected = []
    for ipo in response.data.records:
        if ipo.board != "Mainboard" or not ipo.close_date or ipo.close_date < start:
            counts["skipped_missing_dates_or_board"] += 1
            continue
        original = ipo.sources["name"]
        stamp = original.snapshot_at or original.retrieved_at
        if stamp > original.retrieved_at:
            data.imported_errors.append(f"{ipo_identity(ipo)}: catalog timestamp is inconsistent")
            continue
        source = Provenance(name=original.name, url=original.url, observed_at=stamp,
                            published_at=stamp, retrieved_at=original.retrieved_at)
        key = ipo_identity(ipo)
        data.issues.append(Issue(ipo_id=key, company=ipo.name, symbol=ipo.symbol, board=ipo.board,
                                 open_date=ipo.open_date, close_date=ipo.close_date, listing_date=ipo.listing_date,
                                 source=source))
        fields = ipo.model_dump(mode="json", exclude_none=True, exclude={
            "sources", "slug", "subscription_times", "qib_times", "nii_times", "retail_times",
            "gmp_inr", "listing_gain_percent",
        })
        data.observations.append(Observation(ipo_id=key, kind="ipo", data=fields, source=source))
        day = stamp.astimezone(INDIA).date()
        if ipo.open_date and ipo.open_date <= day and source.retrieved_at <= cutoff(ipo.close_date):
            # The catalog uses one snapshot for all categories. Keep it distinct from a final tally.
            demand = {category: float(value) for category, value in (
                ("qib", ipo.qib_times), ("nii", ipo.nii_times), ("retail", ipo.retail_times),
                ("overall", ipo.subscription_times),
            ) if value is not None}
            if demand:
                data.observations.append(Observation(ipo_id=key, kind="subscription", source=source,
                    data=dict(day=day.isoformat(), status="Unconfirmed", **demand)))
        if ipo.slug and ipo.listing_date and ipo.listing_date <= current:
            selected.append(ipo)
    for ipo in sorted(selected, key=lambda item: item.listing_date)[:details]:
        counts["detail_requests"] += 1
        detail = provider.detail(ipo.slug)
        if detail.data is None:
            counts["detail_failures"] += 1
            continue
        for row in published_detail(detail.data):
            stamp = row.source.observed_at or row.source.snapshot_at
            if stamp is None or stamp > row.source.retrieved_at:
                continue
            # A day-wise listing published in a later snapshot is not an archived pre-bid release.
            data.observations.append(Observation(
                ipo_id=ipo_identity(ipo), kind="subscription", data=row.model_dump(mode="json", exclude={"source"}),
                source=Provenance(name=row.source.name, url=row.source.url, observed_at=stamp,
                                  retrieved_at=row.source.retrieved_at),
            ))
            counts["detail_rows"] += 1
    data.timestamp = utc_now()
    return data, counts
