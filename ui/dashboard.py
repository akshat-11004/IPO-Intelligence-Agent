from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from agents.data_agent import DataAgent
from agents.ipo_analysis import ipo_identity
from data_sources.import_provider import IMPORT_COLUMNS, import_issue, read_csv, validation_summary
from data_sources.models import INDIA, IPO, Source, utc_now


UNAVAILABLE = "Unavailable"
FIELD_LABELS = {
    "name": "Company", "symbol": "Symbol", "board": "Board", "industry": "Industry",
    "sector": "Sector", "open_date": "Opens", "close_date": "Closes",
    "allotment_date": "Allotment", "listing_date": "Listing", "price_band_min_inr": "Price band low (₹)",
    "price_band_max_inr": "Price band high (₹)", "issue_price_inr": "Final issue price (₹)",
    "lot_size_shares": "Shares per lot", "minimum_application_lots": "Minimum application lots",
    "issue_size_cr": "Issue size (₹ crore)",
    "fresh_issue_cr": "Fresh issue (₹ crore)", "ofs_cr": "Offer for sale (₹ crore)",
    "registrar": "Registrar", "rhp_url": "Red herring prospectus",
    "subscription_times": "Overall subscription", "qib_times": "QIB subscription",
    "nii_times": "NII subscription", "retail_times": "Retail subscription", "gmp_inr": "GMP (₹)",
    "listing_gain_percent": "Reported listing gain (%)",
}


def local_time(stamp: datetime | None) -> str:
    return stamp.astimezone(INDIA).strftime("%d %b %Y, %H:%M IST") if stamp else UNAVAILABLE


def show_value(value, unit: str = "") -> str:
    return f"{value}{unit}" if value is not None else UNAVAILABLE


def refresh_label(source: Source, historical: bool) -> str:
    if historical and source.observed_at and source.observed_at <= utc_now():
        return "Historical observation"
    return source.freshness(utc_now(), timedelta(hours=3))


def private_imports():
    if "private_ipos" not in st.session_state:
        st.session_state.private_ipos = []
    with st.expander("Import CSV or add an IPO"):
        st.caption("Entries are visible only in this Streamlit session. Use figures and links you have permission to use.")
        csv_tab, manual_tab = st.tabs(["Upload CSV", "Manual entry"])
        with csv_tab:
            st.download_button("Download CSV header", ",".join(IMPORT_COLUMNS) + "\n",
                               "ipo-import.csv", "text/csv")
            upload = st.file_uploader("IPO CSV", type=["csv"], max_upload_size=2)
            if st.button("Import rows", disabled=upload is None) and upload is not None:
                records, errors = read_csv(upload.getvalue())
                st.session_state.private_ipos.extend(records)
                if records:
                    st.success(f"Imported {len(records):,} rows.")
                if errors:
                    st.error("\n\n".join(errors[:10]) + (f"\n\n{len(errors)} errors total." if len(errors) > 10 else ""))
                if not records and not errors:
                    st.info("The CSV has no data rows.")
        with manual_tab:
            with st.form("manual_ipo", clear_on_submit=False):
                st.caption("Enter dates as YYYY-MM-DD. Leave unknown values blank.")
                name = st.text_input("Company name")
                board = st.selectbox("Issue board", ["Mainboard", "SME", "Unavailable"])
                symbol = st.text_input("Exchange symbol")
                fields = {
                    key: st.text_input(FIELD_LABELS[key], key=f"manual_{key}")
                    for key in (
                        "open_date", "close_date", "listing_date", "price_band_max_inr",
                        "issue_price_inr", "lot_size_shares", "gmp_inr", "subscription_times",
                    )
                }
                source_url = st.text_input("Source URL")
                observed_at = st.text_input("Observed at (ISO 8601 with time zone)")
                if st.form_submit_button("Save IPO"):
                    try:
                        record = import_issue({
                            **fields, "name": name, "symbol": symbol,
                            "board": board if board != "Unavailable" else None,
                            "source_url": source_url, "observed_at": observed_at,
                        }, "Manual entry")
                    except ValidationError as error:
                        st.error(validation_summary(error))
                    else:
                        st.session_state.private_ipos.append(record)
                        st.success("IPO saved for this session.")
        if st.button("Clear session entries", disabled=not st.session_state.private_ipos):
            st.session_state.private_ipos = []


def display_row(ipo: IPO, today: date) -> dict:
    low, high = ipo.price_band_min_inr, ipo.price_band_max_inr
    if low is not None and high is not None:
        price = f"{low}–{high}"
    elif low is not None:
        price = f"From {low}"
    elif high is not None:
        price = f"Up to {high}"
    else:
        price = UNAVAILABLE
    source = ipo.sources.get("subscription_times") or ipo.sources["name"]
    return {
        "Company": ipo.name, "Symbol": show_value(ipo.symbol), "Board": show_value(ipo.board),
        "Status": ipo.status(today), "Closes": show_value(ipo.close_date),
        "Lists": show_value(ipo.listing_date), "Price band (₹)": price,
        "Overall subscription": show_value(ipo.subscription_times, "×"),
        "Unofficial GMP (₹)": show_value(ipo.gmp_inr), "Data freshness": refresh_label(
            source, ipo.status(today) == "Listed"
        ),
    }


def sorts_by_status(ipo: IPO, today: date):
    status = ipo.status(today)
    if status == "Open":
        return 0, (ipo.close_date or date.max).toordinal(), ipo.name.casefold()
    if status == "Upcoming":
        return 1, (ipo.open_date or date.max).toordinal(), ipo.name.casefold()
    if status == "Listed":
        return 2, -(ipo.listing_date or date.min).toordinal(), ipo.name.casefold()
    return 3, 0, ipo.name.casefold()


def render_watchlist(records: list[IPO], today: date, agent: DataAgent | None, extra_subscription: bool):
    st.subheader("IPO watchlist")
    left, right = st.columns([2, 1])
    query = left.text_input("Search company or symbol", placeholder="Company name or ticker").casefold().strip()
    board = right.selectbox("Board", ["Mainboard", "SME", "Mainboard and SME", "Unclassified / SSE"])
    selected_boards = {
        "Mainboard": {"Mainboard"}, "SME": {"SME"}, "Mainboard and SME": {"Mainboard", "SME"},
        "Unclassified / SSE": {None, "SSE"},
    }[board]
    matching = [
        ipo for ipo in records if ipo.board in selected_boards
        and (query in ipo.name.casefold() or query in (ipo.symbol or "").casefold())
    ]
    recent_since = today - timedelta(days=30)
    groups = {
        "Open": [ipo for ipo in matching if ipo.status(today) == "Open"],
        "Upcoming": [ipo for ipo in matching if ipo.status(today) == "Upcoming"],
        "Recently listed": [ipo for ipo in matching if ipo.status(today) == "Listed"
                            and ipo.listing_date >= recent_since],
    }
    for column, (label, issues) in zip(st.columns(3), groups.items(), strict=True):
        column.metric(label, len(issues), border=True)
    status = st.selectbox("Issue status", ["Open, upcoming and recent", *groups, "All statuses"])
    if status == "All statuses":
        visible = matching
    elif status in groups:
        visible = groups[status]
    else:
        visible = [ipo for issues in groups.values() for ipo in issues]
    visible.sort(key=lambda ipo: sorts_by_status(ipo, today))
    if not visible:
        st.info("No records match these filters. Change the filters or import an IPO.")
        return
    prediction_columns = {}
    if st.checkbox("Show ML prediction columns"):
        from ui.ml_pages import add_dashboard_predictions

        estimates = add_dashboard_predictions(visible, agent, extra_subscription)
        labels = {"listing_classifier": "Opening ≥10% probability", "thirty_day_classifier": "30-day target probability",
                  "listing_regressor": "Estimated opening return"}
        sort_by = st.selectbox("Sort by validated prediction", ["IPO order", *labels.values()])
        if st.checkbox("Only show IPOs with a validated estimate"):
            visible = [ipo for ipo in visible if any(value is not None for value in estimates[ipo_identity(ipo)].values())]
        if sort_by != "IPO order":
            key = next(key for key, label in labels.items() if label == sort_by)
            visible.sort(key=lambda ipo: (
                estimates[ipo_identity(ipo)][key] is None, -(estimates[ipo_identity(ipo)][key] or 0),
            ))
        for ipo in visible:
            values = estimates[ipo_identity(ipo)]
            prediction_columns[ipo_identity(ipo)] = {
                **{labels[key]: (float(value) * (100 if key.endswith("classifier") else 1)) if value is not None
                   else None for key, value in values.items()},
                "Prediction status": "Available" if any(value is not None for value in values.values()) else "Unavailable",
            }
        st.caption("Prediction values are percentages. Unavailable values sort after estimates.")
        if not visible:
            st.info("No validated estimates match these filters.")
            return
    st.dataframe(pd.DataFrame([display_row(ipo, today) | prediction_columns.get(ipo_identity(ipo), {}) for ipo in visible]),
                 hide_index=True, width="stretch", height=min(355, 38 + 35 * len(visible)))
    st.caption("Open and upcoming use calendar dates in India. Recently listed covers the trailing 30 days plus today. "
               "Subscription is shown in multiples. GMP is unofficial.")
    selected = st.selectbox("View IPO details", range(len(visible)), index=None,
                            format_func=lambda i: (
                                f"{visible[i].name} · {visible[i].symbol or 'Symbol unavailable'}"
                                f" · {visible[i].open_date or 'Opening date unavailable'}"
                            ))
    if selected is not None:
        render_issue(visible[selected], agent, extra_subscription)


def render_issue(ipo: IPO, agent: DataAgent | None, extra_subscription: bool):
    from ui.chat_navigation import open_chat

    st.subheader(ipo.name)
    st.button("Open detailed analysis", on_click=open_analysis, args=(ipo_identity(ipo),))
    st.button("Analyse this IPO", on_click=open_chat, args=("Analyse this IPO.", (ipo_identity(ipo),)))
    if ipo.lot_estimate_inr is not None:
        basis = "final issue price" if ipo.issue_price_inr is not None else "upper price band"
        st.metric(f"One-lot estimate at {basis}", f"₹{ipo.lot_estimate_inr:,.2f}")
    else:
        st.caption("One-lot estimate unavailable.")
    with st.expander("Issue facts and field sources", expanded=True):
        rows = []
        links = {}
        for key, label in FIELD_LABELS.items():
            source = ipo.sources.get(key)
            rows.append({
                "Field": label, "Value": show_value(getattr(ipo, key)),
                "Source": source.name if source else UNAVAILABLE,
                "Observed": local_time(source.observed_at) if source else UNAVAILABLE,
                "Published snapshot": local_time(source.snapshot_at) if source else UNAVAILABLE,
                "Retrieved": local_time(source.retrieved_at) if source else UNAVAILABLE,
            })
            if source and source.url:
                links[str(source.url)] = source.name
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        for url, label in links.items():
            st.link_button(label, url)
        if ipo.rhp_url:
            st.link_button("Open red herring prospectus", str(ipo.rhp_url))
    if agent and ipo.slug:
        with st.expander("Subscription history and offer documents"):
            if st.checkbox("Load published issue details", key=f"detail:{ipo.slug}"):
                result = agent.detail(ipo.slug)
                if result.message:
                    st.warning(result.message + (" Showing the last saved response." if result.data else ""))
                if result.data:
                    detail = result.data
                    source = detail.subscription_source
                    st.link_button(source.name, str(source.url))
                    st.caption(f"Last subscription update {local_time(source.observed_at)}. "
                               f"Snapshot {local_time(source.snapshot_at)}. Retrieved {local_time(source.retrieved_at)}.")
                    if detail.subscription_by_day:
                        st.dataframe(pd.DataFrame([{
                            "Bidding day": day.date,
                            "Overall": show_value(day.total_times, "×"),
                            "QIB": show_value(day.qib_times, "×"),
                            "NII": show_value(day.nii_times, "×"),
                            "Retail": show_value(day.retail_times, "×"),
                        } for day in detail.subscription_by_day]), hide_index=True, width="stretch")
                    else:
                        st.info("Day-wise subscription is unavailable.")
                    if detail.documents:
                        for key, url in detail.documents.items():
                            st.link_button(key.upper(), str(url))
                    else:
                        st.info("Offer-document links are unavailable.")
        board_source = ipo.sources.get("board")
        symbol_source = ipo.sources.get("symbol")
        if (extra_subscription and ipo.symbol and ipo.board in {"Mainboard", "SME"} and
                all(source and source.name == "The IPO List (theipolist.in)"
                    for source in (board_source, symbol_source))):
            with st.expander("ipos.markets subscription snapshot"):
                if st.checkbox("Load subscription snapshot", key=f"subscription:{ipo.slug}"):
                    result = agent.subscription(ipo.symbol, ipo.board)
                    if result.message:
                        st.warning(result.message + (" Showing the last saved response." if result.data else ""))
                    if result.data:
                        item = result.data.response
                        source = result.data.source
                        st.link_button(source.name, str(source.url))
                        st.caption(f"{item.name} · {item.symbol}. Observed {local_time(source.observed_at)}. "
                                   f"Retrieved {local_time(source.retrieved_at)}.")
                        if item.basis == "bids_only":
                            st.caption("The provider has bids but no overall subscription multiple.")
                        overall = (f"At least {item.lower_bound_times}×"
                                   if item.basis == "lower_bound" and item.lower_bound_times is not None
                                   else show_value(item.total_times if item.basis == "exact" else None, "×"))
                        st.write(f"Overall subscription: {overall}")
                        for code, label in {"QIB": "QIB", "NII": "NII", "RII": "Retail"}.items():
                            category = item.categories.get(code)
                            st.write(f"{label}: {show_value(category.times if category else None, '×')}")


def open_analysis(entity: str):
    st.session_state.analysis_requested = entity
    st.session_state.workspace_page = "IPO analysis"
