"""Deterministic fixtures for market feeds, point-in-time model selection and evaluation."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agents.market_agent import build_context, load_context, recent_features
from agents.opening_agent import Evidence, calculate
from agents.opening_chat import Question, opening
from data_sources import market_signals as feed
from data_sources.analysis_models import MarketClose, Reference
from data_sources.base_provider import ProviderError
from data_sources.models import INDIA, IPO, IPOFields
from ml.backtest_opening import evaluate, mature
from ml.opening_market import FEATURES, Bundle, Quantiles, Scores
from ml.opening_market import Tested as Variant
from ml.schemas import DatasetRow, Outcomes
from services.opening import Listing, Rules

NOW = datetime(2026, 12, 23, 12, tzinfo=INDIA)


def source(at=NOW):
    return Reference(name="Fixture", retrieved_at=at, observed_at=at)


def history():
    return [
        Listing(
            name=f"Fixture {i}",
            listed=NOW.date() - timedelta(days=i + 1),
            opening=90 + i,
            price=100,
            source="Test",
            retrieved=NOW,
        )
        for i in range(15)
    ]


def closes():
    days = [NOW.date() - timedelta(days=i) for i in range(40, 0, -1)]
    return [
        MarketClose(session=day, series="Nifty 50", value=i + 200, source=source())
        for i, day in enumerate(days)
        if day.weekday() < 5
    ] + [MarketClose(session=days[-1], series="India VIX", value=23, source=source())]


def bundle(at=NOW):
    data = []
    for name in FEATURES:
        # Deliberately crossed quantiles exercise sorting and signed gross outcomes.
        w = [[v] + [0.0] * len(FEATURES[name]) for v in (20, 5, -10)]
        m = Quantiles(name=name, weights=w, trained=200)
        s = Scores(
            tested=50,
            losses=20,
            losses_identified=5,
            predicted_gains=30,
            start=at.date(),
            end=at.date(),
            mae=10,
            direction=60,
            coverage=50,
            baseline_mae=12,
            baseline_direction=56,
        )
        data.append(Variant(model=m, scores=s))
    return Bundle(version=1, trained_at=at, dataset_at=at, latest_label=at, variants=data)


def test_market_range_uses_only_matching_sessions_and_respects_cutoff():
    ctx = build_context(history(), closes(), {}, None, NOW, bundle())
    assert ctx.selected().model.name == "Nifty + VIX"
    assert ctx.features["nifty_20"] > 0 and ctx.features["vix"] == 23
    assert any("elevated" in risk for risk in ctx.risks())
    issue = IPO.attributed(
        IPOFields(
            name="Example",
            board="Mainboard",
            close_date=NOW.date(),
            price_band_max_inr=100,
            lot_size_shares=10,
        ),
        source(),
    )
    r = calculate(issue, history(), Evidence(), Rules(), NOW)
    r.context = ctx
    r.projection = ctx.forecast(r)
    assert [r.position(2).pnl(p) for p in r.display.prices] == [-200, 100, 400]
    assert "walk-forward" in opening(Question(topic="market"), r).text
    assert "Market-wide ML" in opening(Question(topic="lots"), r).text
    ctx.at += timedelta(hours=3)
    assert ctx.forecast(r) is None


def test_insufficient_inputs_and_future_artifacts_do_not_produce_predictions():
    assert build_context([], closes(), {}, None, NOW, bundle()).selected() is None
    assert build_context(history(), [], {}, None, NOW, bundle(NOW + timedelta(minutes=1))).selected() is None
    assert build_context(history(), [], {}, None, NOW, bundle(NOW - timedelta(days=121))).selected() is None
    assert build_context(history(), [], {}, None, NOW, None).selected() is None
    points = closes()
    points[-1].session -= timedelta(days=1)
    assert build_context(history(), points, {}, None, NOW, bundle()).selected().model.name == "Recent IPOs"
    assert build_context(history(), points[:4], {}, None, NOW, bundle()).features.get("nifty_20") is None


def test_recent_openings_reject_duplicate_conflicts_and_lookahead():
    rows = history()
    rows.extend([rows[0], rows[1].model_copy(update={"opening": Decimal(140)})])
    rows[2].retrieved += timedelta(hours=1)
    rows[3].listed = NOW.date()
    assert recent_features(rows, NOW)[0]["prior_ipo_count"] == 12
    assert not recent_features(rows, NOW + timedelta(days=8))[0]


def test_live_quotes_require_freshness_and_do_not_enter_daily_model(monkeypatch):
    monkeypatch.setattr(feed, "utc_now", lambda: NOW)
    fake = {
        "data": {
            name: {
                "instrument_token": key,
                "timestamp": NOW.isoformat(),
                "last_price": 100,
                "net_change": change,
            }
            for (key, name), change in zip(feed.INDICES.items(), [-1, 2])
        }
    }
    monkeypatch.setattr(feed, "get", lambda *args: fake)
    quotes = feed.market_quotes("test")
    c = build_context(history(), closes(), quotes, None, NOW, bundle())
    assert c.mood == "Negative" and c.features["vix"] == 23
    for delta in (-1, 6, 360):
        assert not feed.current_quote(quotes["Nifty 50"], NOW + timedelta(minutes=delta))


def test_broker_token_confined_to_fixed_host_and_errors_redacted(monkeypatch):
    request = MagicMock()
    monkeypatch.setattr(feed.requests, "get", request)
    with pytest.raises(ProviderError):
        feed.get("https://example.test", "secret-placeholder")
    request.assert_not_called()
    response = request.return_value.__enter__.return_value
    response.status_code = 401
    with pytest.raises(ProviderError, match="token rejected") as exc:
        feed.market_quotes("secret-placeholder")
    assert "secret-placeholder" not in str(exc.value)
    assert not request.call_args.kwargs["allow_redirects"]
    response.status_code = 429
    response.headers = {"Retry-After": "90"}
    with pytest.raises(ProviderError) as exc:
        feed.news()
    assert exc.value.retry_after == timedelta(seconds=90)
    assert "Authorization" not in request.call_args.kwargs["headers"]


def test_daily_candle_adapter_rejects_same_day_and_duplicate(monkeypatch):
    def candle(day):
        return [day.isoformat(), 101, 101, 98, 99, 0, 0]

    data = [candle(NOW - timedelta(days=1))]
    monkeypatch.setattr(feed, "get", lambda *a: {"data": {"candles": data}})
    assert {p.series for p in feed.daily_closes("token", NOW)} == {"Nifty 50", "India VIX"}
    data.append(data[0])
    with pytest.raises(ProviderError):
        feed.daily_closes("token", NOW)
    data[-1] = candle(NOW)
    with pytest.raises(ProviderError):
        feed.daily_closes("token", NOW)


def headline(i, at=NOW):
    return {
        "seendate": at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "language": "English",
        "title": f"Nifty drops {i} points",
        "url": f"https://source{i}.test/news",
    }


def test_private_news_upload_never_reaches_public_cache(monkeypatch):
    raw = "title,url,published_at\n" + "".join(
        f"Nifty rises {i} points,https://test{i}.example/news,{NOW.isoformat()}\n" for i in range(4)
    )
    news = feed.news_csv(raw.encode(), NOW)
    monkeypatch.setattr("agents.market_agent.utc_now", lambda: NOW)
    desk = SimpleNamespace(agent=MagicMock(), history=[], refresh=False)
    c = load_context(desk, {}, private_news=news)
    desk.agent.load.assert_not_called()
    assert c.news_tone == "Positive" and c.news.source == "Private news CSV"
    with pytest.raises(ValueError):
        feed.news_csv(raw.replace("+05:30", "").encode(), NOW)


def test_news_removes_repeats_questions_and_future_headlines():
    data = [
        headline(1),
        headline(2),
        headline(3),
        headline(1),
        headline(4, NOW + timedelta(seconds=1)),
        headline(5, NOW - timedelta(hours=49)),
        headline(6) | {"title": "Will Nifty rise?"},
        headline(7) | {"title": "Other shares fall"},
        headline(8) | {"url": "javascript:alert(1)"},
    ]
    news = feed.parse_news(data, NOW)
    ctx = build_context([], [], {}, news, NOW, None)
    assert len(ctx.headlines) == 4 and ctx.news_tone == "Negative"
    assert any("headlines" in r for r in ctx.risks())
    ctx.at += timedelta(hours=3)
    assert ctx.news_tone == "Unavailable"
    assert not ctx.risks()


def test_private_index_inputs_and_network_failure_leave_fallback_usable(monkeypatch):
    desk = SimpleNamespace(agent=MagicMock(), history=history(), refresh=False)
    desk.agent.load.side_effect = ProviderError("No news")
    monkeypatch.setattr("agents.market_agent.utc_now", lambda: NOW)
    monkeypatch.setattr("agents.market_agent.load_bundle", bundle)
    ctx = load_context(desk, {}, uploaded=closes())
    assert ctx.selected().model.name == "Nifty + VIX"
    assert ctx.news_tone == "Unavailable" and ctx.warnings
    assert desk.agent.load.call_count == 1 and desk.agent.load.call_args.args[0] == "market:gdelt"


def test_walk_forward_never_trains_on_unpublished_labels():
    rows = []
    for i in range(205):
        dt = NOW - timedelta(days=215 - i)
        at = dt.replace(hour=14)
        known = at + timedelta(days=4)
        rows.append(
            DatasetRow(
                ipo_id=f"example-{i}",
                company="Fixture",
                prediction_cutoff=at,
                listing_date=known.date(),
                features=dict.fromkeys(FEATURES["Recent IPOs"], float(i % 11)),
                outcomes=Outcomes(listing_return_pct=float(i % 25 - 10), listing_known_at=known),
            )
        )
    assert rows[0] not in mature(rows, rows[0].outcomes.listing_known_at)
    scores, audit = evaluate(rows, "Recent IPOs", rows[145].prediction_cutoff.date())
    assert scores.tested == 60 and all(a["latest_training_label"] < a["cutoff"] for a in audit)
    assert all(a["lower"] <= a["median"] <= a["upper"] for a in audit)
