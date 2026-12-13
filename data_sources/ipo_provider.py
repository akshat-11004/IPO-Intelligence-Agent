from typing import Any
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.models import DailySubscription, IPO, IPODetail, IPOFields, Source, utc_now


NAME = "The IPO List (theipolist.in)"
CREDIT_URL = "https://theipolist.in/ipo-data"
CATALOG_URL = "https://theipolist.in/data/ipos.json"


def valid_slug(slug: str) -> bool:
    return (
        0 < len(slug) <= 200 and slug.isprintable() and slug not in {".", ".."}
        and not any(character in slug for character in "/\\%")
    )


class Catalog(BaseModel):
    generated_at: AwareDatetime
    ipos: list[dict[str, Any]]
    count: int = Field(ge=0)


class CatalogRow(IPOFields):
    slug: str
    url: HttpUrl


class DetailResponse(BaseModel):
    generated_at: AwareDatetime
    ipo: CatalogRow
    subscription_last_updated: AwareDatetime | None
    subscription_by_day: list[DailySubscription]
    documents: dict[str, HttpUrl | None]


class CatalogFeed(BaseModel):
    records: list[IPO]
    skipped: int


def parse_row(row: dict) -> CatalogRow:
    values = dict(row)
    board = values.get("board")
    values["board"] = {"mainboard": "Mainboard", "sme": "SME", "sse": "SSE"}.get(
        board.casefold() if isinstance(board, str) else ""
    )
    parsed = CatalogRow.model_validate(values)
    if not valid_slug(parsed.slug) or parsed.url.host != "theipolist.in" or parsed.url.scheme != "https":
        raise ValueError("Invalid issue identity")
    return parsed


class IPOListProvider:
    def __init__(self, http: PublicHTTP):
        self.http = http

    def catalog(self) -> CatalogFeed:
        raw = self.http.get_json(CATALOG_URL)
        data = Catalog.model_validate(raw)
        if data.count != len(data.ipos):
            raise ProviderError("The catalog count does not match its rows.")
        retrieved = utc_now()
        records = []
        skipped = 0
        for row in data.ipos:
            try:
                item = parse_row(row)
            except ValueError:
                skipped += 1
                continue
            source = Source(name=NAME, url=item.url, retrieved_at=retrieved, snapshot_at=data.generated_at)
            records.append(IPO.attributed(item, source, item.slug))
        if not records:
            raise ProviderError("The provider returned an empty or invalid catalog.")
        return CatalogFeed(records=records, skipped=skipped)

    def detail(self, slug: str) -> IPODetail:
        if not valid_slug(slug):
            raise ProviderError("Invalid IPO identifier.")
        raw = self.http.get_json(f"https://theipolist.in/data/ipos/{quote(slug, safe='')}.json")
        if not isinstance(raw, dict) or not isinstance(raw.get("ipo"), dict):
            raise ProviderError("The provider returned an invalid issue response.")
        row = parse_row(raw["ipo"])
        if row.slug != slug:
            raise ProviderError("The provider returned a different IPO.")
        data = DetailResponse.model_validate({**raw, "ipo": row})
        source = Source(name=NAME, url=row.url, retrieved_at=utc_now(), snapshot_at=data.generated_at)
        subscription_source = source.model_copy(update={"observed_at": data.subscription_last_updated})
        documents = {key: url for key, url in data.documents.items() if url is not None}
        fields = IPOFields.model_validate({**row.model_dump(), "rhp_url": documents.get("rhp")})
        ipo = IPO.attributed(fields, source, slug)
        if ipo.subscription_times is not None:
            ipo.sources["subscription_times"] = subscription_source
        return IPODetail(
            ipo=ipo, subscription_by_day=sorted(data.subscription_by_day, key=lambda day: day.date),
            subscription_source=subscription_source, documents=documents,
        )
