import csv
import io
from datetime import datetime
from typing import TypeVar

from pydantic import ValidationError

from data_sources.analysis_models import (
    EvidenceModel, FinancialYear, GMPObservation, MarketClose, Peer, Reference, SubscriptionObservation,
)
from data_sources.import_provider import validation_summary
from data_sources.models import INDIA, IPO, IPODetail, utc_now
from data_sources.subscription_provider import SubscriptionSnapshot


CSV_TYPES = {
    "GMP history": GMPObservation, "Subscription history": SubscriptionObservation,
    "Financial statements": FinancialYear, "Peers": Peer, "Market closes": MarketClose,
}
SOURCE_FIELDS = ("observed_at", "source_name", "source_url", "page")
MAX_ROWS = 3_000
T = TypeVar("T", bound=EvidenceModel)


def csv_header(model: type[EvidenceModel]) -> list[str]:
    return [field for field in model.model_fields if field != "source"] + list(SOURCE_FIELDS)


def present(values: dict) -> dict:
    return {key: value for key, value in values.items() if value is not None and
            (not isinstance(value, str) or value.strip())}


def manual_reference(values: dict, name: str = "Manual entry") -> Reference:
    return Reference.model_validate(present({
        "name": values.get("source_name") or name, "url": values.get("source_url"),
        "page": values.get("page"), "observed_at": values.get("observed_at"), "retrieved_at": utc_now(),
    }))


def parse_evidence_csv(raw: bytes, model: type[T], *, defaults: dict | None = None) -> tuple[list[T], list[str]]:
    records, errors = [], []
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if not reader.fieldnames:
            return [], ["The CSV needs a header."]
        headers = [header.strip() for header in reader.fieldnames]
        native_market = model is MarketClose and {"date", "close"} <= {key.casefold() for key in headers}
        if len(set(headers)) != len(headers) or not native_market and set(headers) - set(csv_header(model)):
            return [], ["The CSV has unknown or duplicate headers. Download the matching template."]
        reader.fieldnames = headers
        for count, row in enumerate(reader, start=1):
            if count > MAX_ROWS:
                return [], [f"Upload at most {MAX_ROWS:,} rows per file."]
            if None in row or any(value is None for value in row.values()):
                errors.append(f"Line {reader.line_num}: Column count does not match the header.")
                continue
            if native_market:
                native = {key.casefold(): value for key, value in row.items()}
                selected = (defaults or {}).get("series")
                expected = (defaults or {}).get("index_name") if selected == "Sector" else selected
                published_index = native.get("index name", native.get("indexname", "")).strip()
                if published_index and expected and " ".join(published_index.casefold().split()) != (
                    " ".join(expected.casefold().split())
                ):
                    errors.append(f"Line {reader.line_num}: The file's index does not match the selected series.")
                    continue
                session = native["date"].strip()
                for fmt in ("%d %b %Y", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y"):
                    try:
                        session = datetime.strptime(session, fmt).date().isoformat()
                        break
                    except ValueError:
                        continue
                row = {"session": session, "value": native["close"].replace(",", "").strip()}
            values = {**(defaults or {}), **present(row)}
            source_values = {key: values.pop(key, None) for key in SOURCE_FIELDS}
            try:
                records.append(model.model_validate({
                    **values, "source": manual_reference(source_values, "Uploaded CSV"),
                }))
            except ValidationError as error:
                errors.append(f"Line {reader.line_num}: {validation_summary(error)}")
    except (UnicodeDecodeError, csv.Error):
        return [], ["Upload a valid UTF-8 comma-separated CSV file."]
    return records, errors


def catalog_subscription(ipo: IPO) -> list[SubscriptionObservation]:
    values = {"overall": ipo.subscription_times, "qib": ipo.qib_times,
              "nii": ipo.nii_times, "retail": ipo.retail_times}
    rows = []
    for key, value in values.items():
        source_key = "subscription_times" if key == "overall" else f"{key}_times"
        source = ipo.sources.get(source_key)
        if value is None or source is None:
            continue
        stamp = source.observed_at or source.snapshot_at or source.retrieved_at
        day = stamp.astimezone(INDIA).date()
        if ipo.close_date and ipo.close_date < day:
            day = ipo.close_date
        rows.append(SubscriptionObservation(
            day=day, status="Unconfirmed", source=Reference.from_source(source), **{key: float(value)},
        ))
    return rows


def published_detail(detail: IPODetail) -> list[SubscriptionObservation]:
    source = Reference.from_source(detail.subscription_source)
    last_stamp = source.observed_at
    latest_day = max((item.date for item in detail.subscription_by_day), default=None)
    close = detail.ipo.close_date
    rows = []
    for item in detail.subscription_by_day:
        is_latest = item.date == latest_day and last_stamp and last_stamp.astimezone(INDIA).date() >= item.date
        ref = source if is_latest else source.model_copy(update={"observed_at": None})
        final = bool(is_latest and close and item.date == close and last_stamp.astimezone(INDIA).date() > close)
        rows.append(SubscriptionObservation(
            day=item.date, status="Final" if final else "Ongoing", qib=item.qib_times, nii=item.nii_times,
            retail=item.retail_times, overall=item.total_times, source=ref,
        ))
    if not rows:
        rows.extend(catalog_subscription(detail.ipo))
    return rows


def published_snapshot(ipo: IPO, snapshot: SubscriptionSnapshot) -> list[SubscriptionObservation]:
    response = snapshot.response
    observed = snapshot.source.observed_at
    if observed is None:
        return []
    published_day = observed.astimezone(INDIA).date()
    if ipo.open_date and published_day < ipo.open_date:
        return []
    close = ipo.close_date
    final = bool(close and published_day >= close and response.status in {"closed", "listed"})
    day = min(published_day, close) if close else published_day
    categories = response.categories
    return [SubscriptionObservation(
        day=day, status="Final" if final else "Ongoing", source=Reference.from_source(snapshot.source),
        overall=response.total_times if response.basis == "exact" else None,
        **{key: categories[code].times if code in categories else None
           for key, code in (("qib", "QIB"), ("nii", "NII"), ("retail", "RII"))},
    )]
