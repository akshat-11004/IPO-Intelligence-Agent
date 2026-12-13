from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest
import requests
from pydantic import ValidationError

from agents.data_agent import DataAgent, merge_records
from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.import_provider import import_issue, read_csv
from data_sources.ipo_provider import CATALOG_URL, IPOListProvider
from data_sources.models import IPOFields, Source
from data_sources.subscription_provider import IPOMarketsProvider
from database.repository import PublicCache


STAMP = datetime(2026, 12, 10, 10, tzinfo=timezone.utc)
ROW = {
    "name": "Fictional Testing Industries",
    "slug": "fictional-testing-industries",
    "url": "https://theipolist.in/ipo-details/fictional-testing-industries",
    "board": "mainboard", "symbol": "TESTIPO", "open_date": "2026-12-10",
    "close_date": "2026-12-14", "listing_date": "2026-12-18",
    "price_band_max_inr": 100, "lot_size_shares": 125, "subscription_times": 0,
}
CATALOG = {"ipos": [ROW], "generated_at": STAMP.isoformat(), "count": 1}


def test_catalog_maps_observations_without_inventing_final_price():
    http = Mock()
    http.get_json.return_value = CATALOG
    feed = IPOListProvider(http).catalog()
    http.get_json.assert_called_once_with(CATALOG_URL)
    ipo = feed.records[0]
    assert ipo.subscription_times == 0
    assert ipo.board == "Mainboard"
    assert ipo.issue_price_inr is None
    assert ipo.lot_estimate_inr == Decimal("12500")
    assert ipo.status(date(2026, 12, 14)) == "Open"
    assert ipo.status(date(2026, 12, 15)) == "Closed"
    assert ipo.status(date(2026, 12, 18)) == "Listed"
    assert ipo.sources["subscription_times"].observed_at is None
    assert ipo.sources["subscription_times"].snapshot_at == STAMP


def test_provider_detail_uses_subscription_observation_and_rhp():
    http = Mock()
    http.get_json.return_value = {
        "ipo": ROW, "generated_at": "2026-12-10T11:00:00Z",
        "subscription_last_updated": STAMP.isoformat(),
        "subscription_by_day": [{"date": "2026-12-10", "total_times": 0, "qib_times": None}],
        "documents": {"rhp": "https://example.org/fixture.pdf", "drhp": None},
    }
    detail = IPOListProvider(http).detail(ROW["slug"])
    assert detail.ipo.sources["subscription_times"].observed_at == STAMP
    assert detail.ipo.sources["lot_size_shares"].observed_at is None
    assert detail.subscription_by_day[0].total_times == 0
    assert detail.subscription_by_day[0].qib_times is None
    assert str(detail.ipo.rhp_url) == "https://example.org/fixture.pdf"
    with pytest.raises(ProviderError, match="different IPO"):
        IPOListProvider(http).detail("fictional-other-ipo")


def test_validates_catalog_and_counts_skipped_rows():
    http = Mock()
    http.get_json.return_value = {
        **CATALOG, "count": 2, "ipos": [ROW, {**ROW, "price_band_max_inr": 0}],
    }
    assert IPOListProvider(http).catalog().skipped == 1
    http.get_json.return_value = {**CATALOG, "count": 3}
    with pytest.raises(ProviderError, match="count"):
        IPOListProvider(http).catalog()


def test_optional_subscription_distinguishes_lower_bound():
    http = Mock()
    http.get_json.return_value = {
        "symbol": "TESTIPO", "name": ROW["name"], "board": "mainboard", "as_of": STAMP.isoformat(),
        "basis": "lower_bound", "total_times": None, "lower_bound_times": 1.2,
        "categories": {"QIB": {"times": 0}, "RII": {"times": None}},
    }
    provider = IPOMarketsProvider(http)
    result = provider.subscription("TESTIPO", "Mainboard")
    assert result.response.total_times is None
    assert result.response.lower_bound_times == Decimal("1.2")
    assert result.response.categories["QIB"].times == 0
    assert result.source.observed_at == STAMP
    with pytest.raises(ProviderError, match="different symbol or board"):
        provider.subscription("TESTIPO", "SME")


@pytest.mark.parametrize("price", ["-1", "0", "NaN", "Infinity"])
def test_reject_invalid_issue_price(price):
    with pytest.raises(ValidationError):
        IPOFields(name="Fictional company", issue_price_inr=price)


def test_csv_validates_blank_zero_and_missing_provenance():
    rows, errors = read_csv(
        b"name,board,subscription_times,gmp_inr,issue_price_inr,observed_at\n"
        b"Fictional First,Mainboard,0,-4,,\n"
        b"Fictional Second,SME,1,,0,\n"
        b"Fictional Third,Mainboard,1,,,2026-12-10T10:00:00\n"
        b"Fictional Fourth,Mainboard\n"
    )
    assert len(rows) == 1
    assert len(errors) == 3
    assert rows[0].subscription_times == 0
    assert rows[0].gmp_inr == -4
    assert rows[0].issue_price_inr is None
    assert "issue_price_inr" not in rows[0].sources
    assert rows[0].sources["gmp_inr"].freshness(STAMP, timedelta(hours=3)) == "Observation time unavailable"


def test_merge_preserves_provenance_and_does_not_merge_reissued_symbol():
    http = Mock()
    http.get_json.return_value = CATALOG
    public = IPOListProvider(http).catalog().records[0]
    correction = import_issue(
        {"name": ROW["name"], "board": "Mainboard", "open_date": ROW["open_date"],
         "subscription_times": "2", "observed_at": STAMP.isoformat()}, "Manual",
    )
    later = correction.model_copy(update={"open_date": date(2027, 1, 1)})
    rows, duplicates = merge_records([public, correction, later])
    assert duplicates == 1
    assert len(rows) == 2
    assert rows[0].subscription_times == 2
    assert rows[0].sources["subscription_times"].name == "Manual"
    assert rows[0].sources["symbol"].name == "The IPO List (theipolist.in)"


def test_freshness_separates_snapshot_and_observation():
    source = Source(name="Fictional provider", retrieved_at=STAMP, snapshot_at=STAMP)
    assert source.freshness(STAMP + timedelta(minutes=1), timedelta(hours=3)) == "Recent snapshot"
    stale = source.model_copy(update={"observed_at": STAMP - timedelta(days=1)})
    assert stale.freshness(STAMP, timedelta(hours=3)) == "Stale observation"


def test_cache_fallback_survives_process_restart_and_respects_retry_after(tmp_path, monkeypatch):
    now = STAMP
    monkeypatch.setattr("agents.data_agent.utc_now", lambda: now)
    path = tmp_path / "test.sqlite3"
    agent = DataAgent(PublicCache(path))
    http = Mock()
    http.get_json.return_value = CATALOG
    agent.catalog_provider = IPOListProvider(http)
    assert agent.catalog().data.records[0].name == ROW["name"]
    assert agent.catalog(force=True).message
    assert http.get_json.call_count == 1
    now += timedelta(minutes=61)
    restarted = DataAgent(PublicCache(path))
    fetch = Mock(side_effect=ProviderError("Rate limited", timedelta(minutes=10)))
    restarted.catalog_provider.catalog = fetch
    result = restarted.catalog()
    assert result.message == "Rate limited"
    assert result.data.records[0].name == ROW["name"]
    assert result.fetched_at == STAMP
    now += timedelta(minutes=3)
    assert restarted.catalog(force=True).message == "Rate limited"
    assert fetch.call_count == 1


def response(status, text="", payload=None, headers=None):
    result = Mock(status_code=status, text=text, headers=headers or {})
    result.json.return_value = payload
    return result


def test_robots_rules_prevent_disallowed_download(monkeypatch):
    get = Mock(return_value=response(200, "User-agent: *\nDisallow: /private/\nDisallow: /*?restricted=\n"))
    monkeypatch.setattr(requests, "get", get)
    http = PublicHTTP()
    with pytest.raises(ProviderError, match="disallows"):
        http.get_json("https://example.org/private/data.json")
    with pytest.raises(ProviderError, match="disallows"):
        http.get_json("https://example.org/data.json?restricted=true")
    get.assert_called_once()


def test_http_retries_transient_errors_but_not_access_denials(monkeypatch):
    get = Mock(side_effect=[
        response(200, "User-agent: *\nAllow: /\n"),
        requests.Timeout(), response(503),
        response(200, payload=CATALOG, headers={"Content-Type": "application/json"}),
        response(403),
    ])
    sleep = Mock()
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr("data_sources.base_provider.time.sleep", sleep)
    client = PublicHTTP()
    assert client.get_json("https://example.org/data.json") == CATALOG
    assert sleep.call_args_list[-2:] == [((0.5,),), ((1.0,),)]
    with pytest.raises(ProviderError, match="HTTP 403"):
        client.get_json("https://example.org/data.json")
    assert get.call_count == 5


def test_http_does_not_immediately_retry_rate_limit(monkeypatch):
    get = Mock(side_effect=[response(404), response(429, headers={"Retry-After": "600"})])
    monkeypatch.setattr(requests, "get", get)
    http = PublicHTTP()
    with pytest.raises(ProviderError) as error:
        http.get_json("https://example.org/data.json")
    assert error.value.retry_after == timedelta(minutes=10)
    with pytest.raises(ProviderError, match="retry later"):
        http.get_json("https://example.org/other.json")
    assert get.call_count == 2


def test_provider_encodes_issue_slug_as_one_path_segment():
    slug = "fictional-(testing)&company"
    http = Mock()
    http.get_json.return_value = {
        "ipo": {**ROW, "slug": slug}, "generated_at": STAMP.isoformat(),
        "subscription_last_updated": None, "subscription_by_day": [], "documents": {},
    }
    provider = IPOListProvider(http)
    assert provider.detail(slug).ipo.slug == slug
    http.get_json.assert_called_once_with(
        "https://theipolist.in/data/ipos/fictional-%28testing%29%26company.json"
    )
    with pytest.raises(ProviderError, match="Invalid IPO identifier"):
        provider.detail("../another-issue")
