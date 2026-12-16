import io
import json
from datetime import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from agents.ipo_analysis import IPOAnalysisService, ipo_identity
from data_sources.models import INDIA, utc_now
from ml.cli import csv_bytes, read_dataset
from ml.config import TARGETS, UNAVAILABLE
from ml.dataset_builder import build
from ml.eda import charts, dataset_table
from ml.historical_data_collector import header, read_csv_files
from ml.model_registry import ModelRegistry
from ml.predict import IPOPredictionService, load_models
from ml.schemas import Observation, Provenance
from ui.analysis_inputs import session_evidence


@st.cache_resource(ttl=60, max_entries=2)
def models(versions):
    return load_models(ModelRegistry())


def current_models():
    return models(ModelRegistry().versions())


def active_dataset():
    imported = st.session_state.get("private_historical_dataset")
    if imported is not None:
        return imported
    try:
        return read_dataset()
    except (OSError, ValueError):
        return None


def prediction_value(result):
    if result.value is None:
        return "Unavailable"
    value = result.value * 100 if result.unit == "probability" else result.value
    return f"{value:.1f}%"


def ipo_predictions(ipo, provider, cross_check, catalog, demo):
    st.subheader("Machine Learning Predictions")
    st.caption("Fixed 10% gross hurdle. Day 1 is the listing date.")
    if demo:
        st.info("Model predictions are unavailable for fictional IPOs.")
        return
    trusted = current_models()
    if not trusted:
        st.info(UNAVAILABLE)
        registry = ModelRegistry()
        reasons = [(registry.status(target, "latest") or {}).get("reason") for target in TARGETS]
        for reason in dict.fromkeys(reasons):
            if reason:
                st.caption(reason)
        return
    now = utc_now()
    key = ipo_identity(ipo)
    analysis = IPOAnalysisService([ipo], provider, cross_check, market_catalog=catalog)
    results = IPOPredictionService(analysis, models=trusted).predict(key, now, session_evidence(key))
    for result in results:
        st.markdown(f"**{result.definition}**")
        st.write(prediction_value(result) if result.status == "Available" else result.reason)
        if result.model_version:
            st.caption(f"Model {result.model_version} · trained on {result.training_size} IPOs · "
                       f"{result.trained_at.astimezone(INDIA):%d %b %Y}")
            if result.coverage is not None:
                st.caption(f"Input coverage {result.coverage:.0%}")
            if result.validation:
                st.write(result.validation)
        if result.interval:
            st.caption(f"Historical residual interval {result.interval[0]:.1f}% to {result.interval[1]:.1f}%")
        for warning in result.warnings:
            st.warning(warning)
        if result.missing:
            st.caption("Missing features · " + ", ".join(result.missing))
        if result.supporting_features:
            st.dataframe(pd.DataFrame(result.supporting_features), hide_index=True)
            st.caption("Effects compare each input with its typical training value. They are model associations.")
    for note in dict.fromkeys(note for result in results for note in result.limitations):
        st.caption(note)
    entries = [{"ipo_id": key, "taken_at": now.isoformat(), "result": result.model_dump(mode="json")}
               for result in results if result.status == "Available"]
    if entries:
        st.download_button("Download prediction records", json.dumps(entries, indent=2),
                           "ipo-predictions.json", "application/json")


def add_dashboard_predictions(records, provider, cross_check):
    trusted = current_models()
    now = utc_now()
    analysis = IPOAnalysisService(records, provider, cross_check)
    service = IPOPredictionService(analysis, models=trusted)
    return {
        ipo_identity(ipo): {item.target: item.value for item in service.predict(
            ipo_identity(ipo), now, session_evidence(ipo_identity(ipo)) if trusted and ipo.close_date == now.astimezone(INDIA).date() else None,
        )}
        for ipo in records
    }


def historical_page():
    st.header("Historical Dataset")
    st.caption("Private imports remain in this browser session. Local CLI tools handle training and persistent storage.")
    with st.expander("Import verified historical CSV files"):
        issues = st.file_uploader("Issues CSV", type="csv", max_upload_size=8)
        observations = st.file_uploader("Point-in-time observations CSV", type="csv", max_upload_size=16)
        bars = st.file_uploader("Unadjusted OHLCV CSV", type="csv", max_upload_size=16)
        for table in ("issues", "observations", "bars"):
            st.download_button(f"Download {table} header", ",".join(header(table)) + "\n", f"{table}.csv", "text/csv")
        if st.button("Validate and build private dataset", disabled=issues is None):
            files = {key: file.getvalue() for key, file in
                     (("issues", issues), ("observations", observations), ("bars", bars)) if file is not None}
            with st.spinner("Building point-in-time observations…"):
                raw = read_csv_files(files)
                st.session_state.private_historical_inputs = raw
                st.session_state.private_historical_dataset = build(raw)
        if "private_historical_dataset" in st.session_state and st.button("Clear private import"):
            del st.session_state.private_historical_dataset
            del st.session_state.private_historical_inputs
    private = st.session_state.get("private_historical_inputs")
    if private and private.issues:
        manual_gmp(private)
    dataset = active_dataset()
    if dataset is None:
        st.info("No historical dataset is available. Import source files here or build it with the local CLI.")
        return
    quality_section(dataset)
    rows = dataset_table(dataset)
    if not rows.empty:
        st.dataframe(rows, hide_index=True, width="stretch")
        st.download_button("Download processed CSV", csv_bytes(dataset), "ipo-history.csv", "text/csv")
        buffer = io.BytesIO()
        rows.to_parquet(buffer, index=False)
        st.download_button("Download processed Parquet", buffer.getvalue(), "ipo-history.parquet", "application/octet-stream")
    for index, figure in enumerate(charts(dataset)):
        st.plotly_chart(figure, key=f"history-chart-{index}", width="stretch")
    with st.expander("Evidence provenance"):
        issue_id = st.selectbox("Historical issue", [row.ipo_id for row in dataset.rows], index=None)
        if issue_id:
            issue = next(row for row in dataset.rows if row.ipo_id == issue_id)
            st.dataframe(pd.DataFrame([ref.model_dump(mode="json") for ref in issue.evidence]), hide_index=True)


def manual_gmp(raw):
    with st.expander("Add a verified historical GMP observation"):
        names = {issue.ipo_id: issue.company for issue in raw.issues}
        with st.form("historical-gmp"):
            ipo_id = st.selectbox("IPO", list(names), format_func=names.get)
            gmp = st.number_input("GMP (INR per share)", step=1.0)
            source_name = st.text_input("Source name")
            source_url = st.text_input("Immutable evidence URL")
            observed = st.text_input("Observation time (ISO 8601 with offset)", placeholder="2025-06-26T11:00:00+05:30")
            published = st.text_input("Publication time (ISO 8601 with offset)", placeholder="2025-06-26T12:00:00+05:30")
            confirmed = st.checkbox("I verified that the linked publication contains this reading and timestamp.")
            save = st.form_submit_button("Add GMP observation")
        if save:
            if not confirmed:
                st.error("Confirm the evidence and publication timestamp to add this reading.")
                return
            now = utc_now()
            try:
                entry = Observation(ipo_id=ipo_id, kind="gmp", data={"value_inr": gmp}, source=Provenance(
                    name=source_name, url=source_url, observed_at=datetime.fromisoformat(observed),
                    published_at=datetime.fromisoformat(published), retrieved_at=now, availability="archived_publication",
                ))
            except ValueError:
                st.error("Enter a valid URL and timezone-aware timestamps in observation, publication, and retrieval order.")
                return
            updated = raw.model_copy(update={"observations": [*raw.observations, entry], "timestamp": now})
            st.session_state.private_historical_inputs = updated
            st.session_state.private_historical_dataset = build(updated)
            st.success("Historical GMP evidence added to your session.")


def quality_section(dataset):
    quality = dataset.quality
    if quality.get("master_issues"):
        st.metric("Historical mainboard IPOs", quality["master_issues"])
        st.caption(f"{quality['downloaded_histories']} histories downloaded · "
                   f"{quality['verified_histories']} with accepted price bars")
        st.markdown("Sources · [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) · "
                    "[The IPO List](https://theipolist.in/ipo-data) · [ipos.markets](https://ipos.markets/data) · "
                    "[Yahoo Finance](https://finance.yahoo.com/)")
    st.metric("Historical issues past the decision cutoff", len(dataset.rows))
    st.caption(f"Decision dates {quality.get('cutoff_date_from') or 'Unavailable'} to "
               f"{quality.get('cutoff_date_to') or 'Unavailable'} · Dataset {dataset.version}")
    st.dataframe(pd.DataFrame([{"Target": TARGETS[key], "Usable rows": value}
                               for key, value in quality["usable_by_target"].items()]), hide_index=True)
    with st.expander("Dataset quality report"):
        st.json(quality, expanded=False)


def performance_page():
    st.header("Model Performance")
    dataset = active_dataset()
    if dataset:
        quality_section(dataset)
    registry = ModelRegistry()
    trusted = current_models()
    for target, name in TARGETS.items():
        active = trusted[target][1] if target in trusted else None
        latest = registry.status(target, "latest")
        report = active or latest
        with st.expander(name, expanded=True):
            if not report:
                st.info(UNAVAILABLE)
                continue
            if active:
                st.success("Production model available")
            elif report.get("model_name"):
                st.warning("Research only · " + report.get("status", "EXPERIMENTAL"))
            else:
                st.info("Training unavailable")
            st.caption(f"Version {report['version']} · {report['trained_at'][:10]} UTC")
            if report.get("model_name"):
                st.write(f"{report['model_name']} · {report['training_size']} training IPOs · "
                         f"{report['usable_count']} usable IPOs · calibration {report['calibration']}")
                st.caption(f"Dataset {report['dataset_version']} · {len(report['feature_schema'])} features")
                if "model_weight" in report:
                    weight = report["model_weight"]
                    st.caption(f"Before calibration · {weight:.0%} model · {1-weight:.0%} historical baseline")
            if report.get("reason"):
                st.info(report["reason"])
            if report.get("search"):
                st.dataframe(pd.DataFrame([{
                    "Model": item["model"], "Feature set": item["experiment"], "Walk-forward loss": item["walk_forward_loss"],
                    "Validation loss": item.get("validation_loss"), "Calibration": item.get("calibration"),
                    "Model weight": item.get("model_weight"), "Selection loss": item.get("selection_loss"),
                } for item in report["search"]]), hide_index=True)
            if report.get("test"):
                evaluation_charts(target, report)
            with st.expander("Model metadata"):
                st.json(report, expanded=False)


def evaluation_charts(target, report):
    metrics = report["test"]
    baseline = report["baseline_test"]
    start, end = report["split_ranges"]["test"]
    st.caption(f"Test period {start[:10]} to {end[:10]} · {metrics['n']} IPOs. "
               "Historical test periods may overlap earlier runs.")
    if "confusion" in metrics:
        (tn, fp), (fn, tp) = metrics["confusion"]
        st.write(f"At the {report['threshold']:.1%} cutoff, the model flagged {tp + fp} IPOs. "
                 f"{tp} reached the target. It missed {fn} of the {tp + fn} actual hits.")
        st.caption("Balanced accuracy weights hits and misses equally. Lower Brier scores mean "
                   "smaller probability errors.")
    else:
        st.caption("Mean absolute error (MAE) is measured in percentage points. Lower is better.")
    st.dataframe(pd.DataFrame([{"Metric": key, "Model": value, "Historical baseline": baseline.get(key)}
                               for key, value in metrics.items() if isinstance(value, (int, float))]), hide_index=True)
    if "confusion" in metrics:
        st.plotly_chart(px.imshow(metrics["confusion"], x=["Predicted no", "Predicted yes"],
                                 y=["Actual no", "Actual yes"], text_auto=True, title="Test confusion matrix"),
                        key=f"{target}-confusion")
        for label, x, y, title in (("roc", "fpr", "tpr", "ROC"), ("pr", "recall", "precision", "Precision and recall"),
                                   ("calibration", "predicted", "observed", "Probability calibration")):
            if label in metrics:
                curve = metrics[label]
                figure = go.Figure(go.Scatter(x=curve[x], y=curve[y], mode="lines+markers", name="Model"))
                if label in {"roc", "calibration"}:
                    figure.add_scatter(x=[0, 1], y=[0, 1], mode="lines", name="Reference")
                figure.update_layout(title=title, xaxis_title=x, yaxis_title=y)
                st.plotly_chart(figure, key=f"{target}-{label}")
    elif metrics.get("actual"):
        values = pd.DataFrame({"Actual": metrics["actual"], "Estimated": metrics["predicted"]})
        st.plotly_chart(px.scatter(values, x="Actual", y="Estimated", title="Test opening returns"),
                        key=f"{target}-actual")
        st.plotly_chart(px.histogram(x=metrics["errors"], title="Test prediction errors"), key=f"{target}-errors")
    if report.get("permutation_importance"):
        top = dict(list(report["permutation_importance"].items())[:15])
        st.plotly_chart(px.bar(x=list(top.values()), y=list(top), orientation="h", title="Test permutation importance"),
                        key=f"{target}-importance")
    for name, curve in report.get("partial_dependence", {}).items():
        st.plotly_chart(px.line(x=curve["values"], y=curve["mean_prediction"], markers=True,
                                labels={"x": name, "y": "Mean model estimate"}, title="Partial dependence"),
                        key=f"{target}-dependence-{name}")
