from typing import Literal
from urllib.parse import urlencode

from pydantic import AwareDatetime, BaseModel

from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.models import NonNegative, Source, utc_now


DOCS_URL = "https://ipos.markets/api-docs"
SUBSCRIPTION_URL = "https://ipos.markets/api/v1/subscription"


class Category(BaseModel):
    times: NonNegative | None = None


class SubscriptionResponse(BaseModel):
    symbol: str | None
    name: str
    board: str | None
    status: str | None = None
    as_of: AwareDatetime | None
    basis: Literal["exact", "lower_bound", "bids_only"]
    total_times: NonNegative | None
    lower_bound_times: NonNegative | None
    categories: dict[str, Category]


class SubscriptionSnapshot(BaseModel):
    response: SubscriptionResponse
    source: Source


class IPOMarketsProvider:
    def __init__(self, http: PublicHTTP):
        self.http = http

    def subscription(self, symbol: str, board: str) -> SubscriptionSnapshot:
        url = f"{SUBSCRIPTION_URL}?{urlencode({'symbol': symbol})}"
        data = SubscriptionResponse.model_validate(self.http.get_json(url))
        if not data.symbol or data.symbol.casefold() != symbol.casefold() or data.board != board.lower():
            raise ProviderError("ipos.markets returned a different symbol or board.")
        return SubscriptionSnapshot(
            response=data, source=Source(
                name="ipos.markets", url=DOCS_URL, retrieved_at=utc_now(), observed_at=data.as_of,
            ),
        )
