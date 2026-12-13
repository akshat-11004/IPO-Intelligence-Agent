import csv
import io

from pydantic import AwareDatetime, BaseModel, ConfigDict, HttpUrl, ValidationError, field_validator

from data_sources.models import IPO, IPOFields, Source, utc_now


class ImportedIssue(IPOFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_url: HttpUrl | None = None
    observed_at: AwareDatetime | None = None

    @field_validator("symbol", mode="after")
    @classmethod
    def normalize_symbol(cls, value):
        return value.upper() if value else None


IMPORT_COLUMNS = tuple(ImportedIssue.model_fields)
MAX_ROWS = 2_000


def import_issue(values: dict, label: str) -> IPO:
    cleaned = {key: value for key, value in values.items()
               if value is not None and (not isinstance(value, str) or value.strip())}
    row = ImportedIssue.model_validate(cleaned)
    fields = IPOFields.model_validate(row.model_dump())
    return IPO.attributed(fields, Source(
        name=label, url=row.source_url, retrieved_at=utc_now(), observed_at=row.observed_at,
    ))


def validation_summary(error: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, issue['loc'])) or 'Row'}: {issue['msg']}"
                     for issue in error.errors())


def read_csv(raw: bytes) -> tuple[list[IPO], list[str]]:
    records: list[IPO] = []
    errors: list[str] = []
    try:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        if not reader.fieldnames or "name" not in reader.fieldnames:
            return [], ["A CSV header containing name is required."]
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            return [], ["Duplicate CSV column names are not allowed."]
        if set(reader.fieldnames) - set(IMPORT_COLUMNS):
            return [], ["The CSV contains unknown columns. Use the provided template."]
        for number, row in enumerate(reader, start=1):
            if number > MAX_ROWS:
                return [], [f"Upload at most {MAX_ROWS:,} IPO rows at a time."]
            if None in row or any(value is None for value in row.values()):
                errors.append(f"Line {reader.line_num}: Column count does not match the header.")
                continue
            try:
                records.append(import_issue(row, "Uploaded CSV"))
            except ValidationError as error:
                errors.append(f"Line {reader.line_num}: {validation_summary(error)}")
    except (UnicodeDecodeError, csv.Error):
        return [], ["Upload a valid UTF-8 comma-separated CSV file."]
    return records, errors
