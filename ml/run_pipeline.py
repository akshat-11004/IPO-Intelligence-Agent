"""Resumable personal research workflow. No model is promoted automatically."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

from config.settings import ROOT
from ml.cli import PROCESSED, read_dataset, write_doc
from ml.config import DATA_DIR, TARGETS
from ml.dataset_builder import build
from ml.eda import dataset_table, write_eda
from ml.historical_data_collector import import_folder
from ml.history import collect_all, prepare_inputs
from ml.model_registry import ModelRegistry, atomic_write
from ml.predict import predict_features, PredictionResult
from ml.time_series_split import labelled_rows
from ml.train import train


REPORTS = ROOT / "reports"
OUTPUT = ROOT / "data" / "processed"


def save_json(path, value):
    atomic_write(path, json.dumps(value, indent=2, allow_nan=False, default=str).encode())


def prepare(folder=None):
    if folder:
        raw, master = import_folder(folder), None
    else:
        raw, master = prepare_inputs()
    dataset = build(raw)
    quality = dataset.quality
    if master is not None:
        quality.update(reconstructed=True, master_issues=len(master), earliest_listing=master.listing_date.min(),
                       latest_listing=master.listing_date.max(), downloaded_histories=int(
                           pd.read_parquet(DATA_DIR / "stock_prices.parquet", columns=["ipo_id"]).ipo_id.nunique()),
                       verified_histories=len({bar.ipo_id for bar in raw.bars}),
                       master_open_pairs=int(((master.listing_open != "") & (master.issue_price != "")).sum()),
                       missing_schedule=int((master.ipo_close_date == "").sum()))
    write_doc(PROCESSED, dataset)
    table = dataset_table(dataset)
    if not table.empty:
        table["target_30d"] = table.target_30_days
        table["target_listing_return"] = table.listing_return_pct
        table["days_to_10_percent"] = table.first_target_day
        table["max_return_30d"] = table.max_return_pct
        table["min_return_30d"] = table.min_return_pct
        table["closing_return_30d"] = table.holding_close_return_pct
        for target in TARGETS:
            table["eligible_" + target] = table.ipo_id.isin([row.ipo_id for row in labelled_rows(dataset, target)])
        for name in ("qib_log", "retail_log", "nii_log", "overall_log", "issue_size_log", "pe", "net_margin"):
            table[name + "_available"] = table[name].notna()
    for output, name in ((OUTPUT, "ml_dataset"), (DATA_DIR / "export", "dataset")):
        atomic_write(output / f"{name}.parquet", table.to_parquet(index=False))
        atomic_write(output / f"{name}.csv", table.to_csv(index=False).encode("utf-8-sig"))
    save_json(REPORTS / "data_quality_report.json", quality)
    write_eda(dataset, DATA_DIR / "eda.html")
    print(f"Prepared {len(table)} IPO decisions. Mature usable observations {quality['usable_by_target']}", flush=True)
    return dataset


def train_all(dataset, registry):
    for target in TARGETS:
        print(f"Training {target}", flush=True)
        model, report = train(dataset, target)
        saved = registry.save(target, report, model)
        print(target, saved.get("status", "Unavailable"), saved.get("reason"), flush=True)


def verify_loaded(registry, target, version):
    model, report = registry.load(target, version, research=True)
    if "preprocess" not in model.pipeline.named_steps:
        raise ValueError("Missing preprocessing pipeline")
    sample = report["verification"]
    prediction = PredictionResult(target=target, definition=TARGETS[target],
                                  unit="percent" if target == "listing_regressor" else "probability")
    result = predict_features(target, sample["input"], model, report, prediction).value
    if result is None:
        raise ValueError("Inference service rejected the saved example")
    if not np.isclose(result, sample["expected"], atol=1e-10, rtol=1e-10):
        raise ValueError("Saved prediction differs from the in-memory prediction")
    return result


def verify(registry):
    checks = {}
    for target in TARGETS:
        path, report = registry.manifest(target, pointer="latest")
        if not report.get("artifact_sha256"):
            checks[target] = {"verified": False, "reason": report.get("reason")}
            continue
        command = [sys.executable, "-m", "ml.run_pipeline", "--reload", target, report["version"]]
        result = subprocess.run(command, capture_output=True, text=True, timeout=90, cwd=ROOT)
        if result.returncode:
            raise RuntimeError(f"{target} reload failed: {result.stderr[-500:]}")
        artifact = path / "pipeline.joblib"
        checks[target] = dict(verified=True, path=str(artifact), bytes=artifact.stat().st_size,
                              version=report["version"], reloaded=float(result.stdout),
                              expected=report["verification"]["expected"])
        print(target, "verified", artifact, artifact.stat().st_size, flush=True)
    save_json(REPORTS / "reload_checks.json", checks)


def evaluate_all(registry):
    metrics, rows = {}, []
    summary = ["# IPO model training", "", "Production deployment requires separate approval.", ""]
    for target in TARGETS:
        path, report = registry.manifest(target, pointer="latest")
        metrics[target] = {key: report.get(key) for key in (
            "version", "dataset_version", "model_name", "feature_schema", "status", "eligible", "reason",
            "split_sizes", "split_ranges", "threshold", "calibration", "validation", "baseline_validation",
            "prediction_coverage", "test", "baseline_test", "loss_interval_95", "equivalent_experiments",
            "model_weight", "historical_baseline", "selection_loss", "partial_windows_excluded",
        )}
        summary.extend([f"## {target}", "", f"{report.get('status', 'Unavailable')} · {report.get('model_name', '')}",
                        "", report.get("reason") or "Eligible for review.", ""])
        if "test" not in report:
            continue
        loss = "mae" if target == "listing_regressor" else "brier"
        summary.extend([f"Training rows {report['training_size']}, test rows {report['test']['n']}. "
                        f"Test {loss} {report['test'][loss]:.4f}, baseline {report['baseline_test'][loss]:.4f}.",
                        "", f"Features {', '.join(report['feature_schema'])}", "", f"Artifact {path / 'pipeline.joblib'}", ""])
        for trial in report["search"]:
            if "validation" in trial:
                rows.append(dict(target=target, experiment=trial["experiment"], model=trial["model"],
                                 walk_forward_loss=trial["walk_forward_loss"], calibration=trial["calibration"],
                                 model_weight=trial.get("model_weight"), selection_loss=trial.get("selection_loss"),
                                 validation_loss=trial["validation_loss"], n=trial["validation"]["n"],
                                 baseline_loss=report["baseline_validation"][loss], metric=loss))
    atomic_write(REPORTS / "training_summary.md", "\n".join(summary).encode())
    atomic_write(REPORTS / "model_comparison.csv", pd.DataFrame(rows).to_csv(index=False).encode())
    save_json(REPORTS / "regression_metrics.json", metrics.pop("listing_regressor"))
    save_json(REPORTS / "classification_metrics.json", metrics)
    print(f"Reports in {REPORTS}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for action in ("all", "collect", "prepare", "train", "evaluate", "verify", "resume"):
        parser.add_argument("--" + action, action="store_true")
    parser.add_argument("--input", type=Path, help="Use a local verified CSV directory instead of public downloads")
    parser.add_argument("--reload", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    registry = ModelRegistry()
    if args.reload:
        print(verify_loaded(registry, *args.reload))
        return
    full = args.all or args.resume
    if not any((full, args.collect, args.prepare, args.train, args.evaluate, args.verify)):
        parser.error("Specify --all or one or more stages")
    if (full or args.collect) and not args.input:
        collect_all(args.resume)
    if full or args.prepare:
        prepare(args.input)
    if full or args.train:
        train_all(read_dataset(), registry)
    if full or args.evaluate or args.train:
        evaluate_all(registry)
    if full or args.verify or args.train:
        verify(registry)


if __name__ == "__main__":
    main()

