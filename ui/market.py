"""Market inputs and transparent out-of-sample performance for IPO Explorer."""

import os

import streamlit as st

from agents.loss_agent import study
from agents.market_agent import load_context
from agents.opening_chat import when
from data_sources.analysis_models import MarketClose
from data_sources.analysis_provider import parse_evidence_csv
from data_sources.market_signals import in_session, news_csv
from data_sources.models import utc_now


def setting(name):
    if os.getenv(name):
        return os.getenv(name)
    try:
        return st.secrets.get(name)
    except (FileNotFoundError, KeyError):
        return None


def loss_results():
    data = study()
    if not data:
        return
    result = data["test"]
    st.markdown("**Separate loss detection test**")
    st.write(
        f"{data['winner']} flagged {result['caught']} of {result['losses']} losses over {result['n']} IPOs. It also raised {result['false_alarms']} false alarms."
    )
    st.caption(
        f"Loss recall {result['recall']:.1%} | precision {result['precision']:.1%} | accuracy {result['accuracy']:.1%} | balanced accuracy {result['balanced']:.1%}. Break-even counts as no loss."
    )
    st.caption(
        f"Brier score {result['brier']:.3f} vs {result['baseline']:.3f} for the training loss rate. Lower is better. Calibration error {result['ece']:.1%}."
    )
    if not data["eligible"]:
        st.info(
            "Loss probability withheld. The study needs enough pre-bid company evidence and must pass calibration and loss-detection checks."
        )
    st.caption("Model selection period only. The final test above was reserved for the selected classifier.")
    st.dataframe(
        [
            {
                "Classifier": name,
                "Brier score": round(s["brier"], 3),
                "Loss recall": f"{s['recall']:.1%}",
                "Precision": f"{s['precision']:.1%}",
            }
            for name, s in data["validation"].items()
        ],
        hide_index=True,
    )
    st.caption("Training inputs - " + ", ".join(k.replace("_", " ") for k in data["fields"]))
    st.caption(
        f"Test decisions from {data['start'][:10]} to {data['end'][:10]}. The separate quantile model had {data['quantiles']['mae']:.2f} percentage points of mean absolute error and {data['quantiles']['coverage']:.1%} range coverage."
    )
    st.caption(
        f"Historical coverage | {data['coverage']['qib_log']} dated institutional readings | {data['coverage']['revenue_growth']} revenue growth records."
    )


def market_panel(desk):
    panel = st.expander("Market conditions and model results")
    token = setting("UPSTOX_ACCESS_TOKEN") if setting("IPO_PRIVATE_UPSTOX") == "1" else None
    with panel:
        with st.popover("Add private market data"):
            st.caption(
                "Upload one CSV per index with Date and Close columns. Include at least 21 consecutive completed sessions for Nifty 50. Files stay in this session."
            )
            uploaded = []
            for series in ("Nifty 50", "India VIX"):
                file = st.file_uploader(series + " closes", type="csv", key="market_" + series)
                if file:
                    values, errors = parse_evidence_csv(
                        file.getvalue(), MarketClose, defaults={"series": series}
                    )
                    if (
                        errors
                        or len({v.session for v in values}) != len(values)
                        or any(v.series != series for v in values)
                    ):
                        st.warning(f"{series} file rejected. Check dates, duplicate rows and the index name.")
                    else:
                        uploaded.extend(values)
            private_news = None
            news_file = st.file_uploader(
                "English market news",
                type="csv",
                key="market_news_upload",
                help="Up to 75 headlines from the last 48 hours. Columns are title, url and published_at with time zone. Use HTTPS links and Nifty or Sensex headlines.",
            )
            if news_file:
                try:
                    private_news = news_csv(news_file.getvalue(), utc_now())
                except ValueError as e:
                    st.warning(str(e))
        if not token:
            st.caption(
                "For live index snapshots, configure Upstox on a private installation. CSVs supply daily closes only."
            )
    with st.spinner("Checking market data and recent headlines..."):
        ctx = load_context(desk, st.session_state, token, uploaded, private_news)
    desk.context = ctx
    selected = ctx.selected()
    if selected:
        desk.ml_enabled = st.toggle(
            "Use market ML for listing estimates",
            key="market_ml",
            help="Replaces issuer comparisons with a market-wide return range. Switch off to return to comparable IPOs.",
        )
        if desk.ml_enabled:
            stats = selected.scores
            if stats.losses and not stats.losses_identified:
                st.warning(
                    f"The median forecast missed all {stats.losses} losing listings in the backtest. A loss is possible even when the range starts at break-even."
                )
            st.caption(
                f"Market ML uses {selected.model.name}. The estimated returns apply to all eligible IPOs. Only the offer price and allotment change the rupee amounts."
            )
    risks = ctx.risks()
    if risks:
        st.warning(" ".join(risks))
    with panel:
        st.caption(
            "Market snapshot at " + when(ctx.at) + ". Refresh public data to request another snapshot."
        )
        st.write(f"**Live sentiment**  {ctx.mood}  ·  **Market news**  {ctx.news_tone}")
        for q in ctx.quotes.values():
            st.caption(
                f"Upstox · {q.index} {q.value:,.2f} ({q.change:+.2f}% vs previous close) · {when(q.source.observed_at)}"
            )
        if not in_session(ctx.at):
            st.caption("Outside regular market hours. Live sentiment is unavailable.")
        elif not ctx.quotes:
            st.caption("No fresh intraday quotes. Live sentiment needs both Nifty 50 and India VIX.")
        st.caption(
            "Live sentiment is positive when Nifty rises and VIX holds or falls, negative for the reverse, and mixed otherwise."
        )
        for series in ("Nifty 50", "India VIX"):
            rows = [p for p in ctx.market.history if p.series == series]
            if not rows:
                st.write(f"**{series}**  ·  Daily closes unavailable")
                continue
            latest = rows[-1]
            st.write(f"**{series}**  {latest.value:,.2f}  ·  {latest.session:%d %b %Y}")
            st.caption(f"{latest.source.name} · retrieved {when(latest.source.retrieved_at)}")
            if series == "Nifty 50" and ctx.features.get("nifty_20") is not None:
                st.write(
                    f"{ctx.market.classification} · 5 sessions {ctx.features['nifty_5']:+.2f}% · 20 sessions {ctx.features['nifty_20']:+.2f}%"
                )
            elif series == "Nifty 50" or ctx.features.get("vix") is None:
                st.caption("Stale, incomplete or mismatched history. Excluded from ML.")
        if ctx.ipo_source:
            st.caption("Recent IPOs · Kredfit openings retrieved " + when(ctx.ipo_source.retrieved_at))
        if ctx.features.get("prior_ipo_median") is not None:
            st.write(
                f"**Recent IPOs**  {ctx.features['prior_ipo_count']} openings in 90 days. Median return of the latest group {ctx.features['prior_ipo_median']:+.2f}%."
            )
        st.markdown(
            "**Market headlines**"
            if private_news
            else "**Market headlines**  ·  [The GDELT Project](https://www.gdeltproject.org/)"
        )
        if ctx.news:
            st.caption("Headline source - " + ctx.news.source)
            st.caption(
                f"Retrieved {when(ctx.news.retrieved)} · {len(ctx.headlines)} unique English headlines mentioning Nifty or Sensex in 48 hours."
            )
        if ctx.headlines:
            up = sum(item.tone > 0 for item in ctx.headlines)
            down = sum(item.tone < 0 for item in ctx.headlines)
            st.write(f"{up} positive · {down} negative · {len(ctx.headlines) - up - down} inconclusive")
            st.dataframe(
                [
                    {
                        "Outlet": a.key,
                        "First seen": when(a.seen),
                        "Tone": {-1: "Negative", 0: "Inconclusive", 1: "Positive"}[a.tone],
                        "Source": str(a.url),
                    }
                    for a in ctx.headlines
                ],
                column_config={"Source": st.column_config.LinkColumn(display_text="Read")},
                hide_index=True,
            )
        st.caption(
            "Headline keywords require three directional items across two outlets. News and intraday moves flag risks. Historical news and quote snapshots were unavailable for training."
        )
        for warning in ctx.warnings:
            st.caption(warning)
        loss_results()
        st.markdown("**Walk-forward backtest**")
        if not ctx.bundle:
            st.info(
                "Market model unavailable. Run python -m ml.backtest_opening with the prepared local dataset."
            )
            return
        if not selected:
            st.info("No fresh compatible inputs or model. Using historical comparisons.")
        for v in ctx.bundle.variants:
            s = v.scores
            st.write(f"**{v.model.name}** · {s.tested} tests from {s.start:%d %b %Y} to {s.end:%d %b %Y}")
            st.write(
                f"Median forecast error (mean absolute) **{s.mae:.2f} percentage points** · correct direction **{s.direction:.1f}%** · actual return inside the range **{s.coverage:.1f}%**"
            )
            st.caption(
                f"Median predicted a gain {s.predicted_gains} times. It identified {s.losses_identified} of {s.losses} loss-making openings."
            )
            st.caption(
                f"Trailing two-year median on the same tests · error {s.baseline_mae:.2f} points · direction {s.baseline_direction:.1f}%"
            )
        st.caption(
            f"Trained {when(ctx.bundle.trained_at)}. Each test quarter used only earlier known outcomes. The benchmark is an unfiltered median, separate from the dashboard's issuer comparisons. Direction accuracy can reflect a prevalence of positive listings. It is not a probability of profit."
        )
