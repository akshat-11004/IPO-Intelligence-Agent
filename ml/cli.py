import argparse
import json
from datetime import date, datetime
from pathlib import Path

from ml.config import DATA_DIR, START_DATE, TARGETS, TrainingConfig
from ml.dataset_builder import build
from ml.eda import dataset_table, write_eda
from ml.historical_data_collector import collect, header, import_folder
from ml.model_monitoring import monitor
from ml.model_registry import ModelRegistry, atomic_write
from ml.predict import PredictionResult
from ml.schemas import Dataset, HistoricalInputs
from ml.train import train


RAW = DATA_DIR / "raw.json"
PROCESSED = DATA_DIR / "dataset.json"


def read_dataset(path=PROCESSED):
    return Dataset.model_validate_json(path.read_bytes())


def csv_bytes(dataset):
    table = dataset_table(dataset)
    for name in table.select_dtypes(include=["object", "string"]):
        table[name] = table[name].map(lambda value: "'" + value if isinstance(value, str) and
                                    value.lstrip().startswith(("=", "@", "\t", "+", "-")) else value)
    return table.to_csv(index=False).encode("utf-8-sig")


def write_doc(path, model):
    atomic_write(path, model.model_dump_json(indent=2).encode())


def make_parser():
    parser = argparse.ArgumentParser(description="Collect, audit and train the local IPO prediction models.")
    commands = parser.add_subparsers(dest="action", required=True)
    step = commands.add_parser("collect", help="Capture the documented public IPO catalog.")
    step.add_argument("--since", type=date.fromisoformat, default=START_DATE)
    step.add_argument("--details", type=int, choices=range(11), default=0)
    step.add_argument("--output", type=Path, default=RAW)
    step = commands.add_parser("template", help="Write empty CSV headers for verified historical inputs.")
    step.add_argument("--output", type=Path, required=True)
    step = commands.add_parser("import-csv")
    step.add_argument("--input", type=Path, required=True)
    step.add_argument("--output", type=Path, default=RAW)
    step = commands.add_parser("build")
    step.add_argument("--input", type=Path, default=RAW)
    step.add_argument("--output", type=Path, default=PROCESSED)
    step.add_argument("--export-dir", type=Path)
    for action in ("validate", "eda", "train", "monitor"):
        step = commands.add_parser(action)
        step.add_argument("--dataset", type=Path, default=PROCESSED)
        if action == "eda":
            step.add_argument("--output", type=Path, default=DATA_DIR / "eda.html")
        if action == "train":
            step.add_argument("--target", choices=TARGETS, action="append")
            step.add_argument("--config", type=Path)
        if action == "monitor":
            step.add_argument("--journal", type=Path, required=True)
            step.add_argument("--target", choices=TARGETS, required=True)
    for action in ("evaluate", "promote"):
        step = commands.add_parser(action)
        step.add_argument("--target", choices=TARGETS, required=True)
        step.add_argument("--version")
    return parser


def main():
    parser = make_parser()
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


def run(args):
    action = args.action
    if action == "collect":
        batch, counts = collect(args.since, details=args.details)
        write_doc(args.output, batch)
        print(json.dumps(counts, indent=2))
        return
    if action == "template":
        for table in ("issues", "observations", "bars"):
            path = args.output / f"{table}.csv"
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                atomic_write(path, (",".join(header(table)) + "\n").encode())
        return
    if action == "import-csv":
        data = import_folder(args.input)
        write_doc(args.output, data)
        print(json.dumps({"issues": len(data.issues), "observations": len(data.observations),
                          "bars": len(data.bars), "validation_messages": data.imported_errors}, indent=2))
        return
    if action == "build":
        dataset = build(HistoricalInputs.model_validate_json(args.input.read_bytes()))
        write_doc(args.output, dataset)
        if args.export_dir:
            args.export_dir.mkdir(parents=True, exist_ok=True)
            atomic_write(args.export_dir / "dataset.csv", csv_bytes(dataset))
            dataset_table(dataset).to_parquet(args.export_dir / "dataset.parquet", index=False)
        print(json.dumps(dataset.quality, indent=2))
        return
    registry = ModelRegistry()
    if action == "evaluate":
        _, metadata = registry.manifest(args.target, version=args.version, pointer="latest")
        print(json.dumps(metadata, indent=2))
        return
    if action == "promote":
        print(f"Promoted {registry.promote(args.target, args.version)}")
        return
    dataset = read_dataset(args.dataset)
    if action == "validate":
        print(json.dumps(dataset.quality, indent=2))
    elif action == "eda":
        write_eda(dataset, args.output)
        print(args.output)
    elif action == "train":
        config = TrainingConfig.model_validate_json(args.config.read_bytes()) if args.config else TrainingConfig()
        for target in args.target or TARGETS:
            model, metadata = train(dataset, target, config)
            saved = registry.save(target, metadata, model)
            print(json.dumps({key: saved.get(key) for key in ("target", "version", "eligible", "usable_count", "reason")}))
    elif action == "monitor":
        items = json.loads(args.journal.read_bytes())
        entries = [(item["ipo_id"], datetime.fromisoformat(item["taken_at"]), PredictionResult.model_validate(item["result"]))
                   for item in items]
        _, metadata = registry.manifest(args.target)
        print(json.dumps(monitor(entries, dataset, metadata), indent=2))


if __name__ == "__main__":
    main()
