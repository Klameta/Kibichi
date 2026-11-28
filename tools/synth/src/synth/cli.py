import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

from .audio import render_with_piper
from .database import default_sqlite_url, insert_dataset
from .generator import SCENARIO_LABELS, generate_dataset

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BG_MODEL = PACKAGE_ROOT / "models" / "bg_BG-dushka-medium.onnx"
DEFAULT_EN_MODEL = PACKAGE_ROOT / "models" / "en_US-lessac-medium.onnx"


def _write_jsonl(path, records):
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for record in records:
            output.write(
                json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            output.write("\n")


def _validate_audio_setup(executable, models):
    if shutil.which(executable) is None and not Path(executable).is_file():
        raise RuntimeError(
            f"Piper executable '{executable}' was not found. Install the audio extra "
            "or pass --piper with the executable path."
        )
    for language, model in models.items():
        if not model.is_file():
            raise RuntimeError(
                f"The {language} Piper model is missing: {model}. Download a licensed "
                "Piper voice model and its matching .onnx.json file; see tools/synth/README.md."
            )
        config_path = Path(str(model) + ".json")
        if not config_path.is_file():
            raise RuntimeError(
                f"The {language} Piper model config is missing: {config_path}."
            )


def generate(args):
    output_dir = Path(args.output).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    dataset = generate_dataset(args.calls, args.reports, args.seed)
    audio_dir = output_dir / "audio"
    audio_dir.mkdir(exist_ok=True)
    for existing in audio_dir.iterdir():
        if existing.is_file() and re.fullmatch(r"call-\d{6}\.wav", existing.name):
            existing.unlink()

    if not args.no_audio:
        models = {
            "bg": Path(args.bg_model).expanduser().resolve(),
            "en": Path(args.en_model).expanduser().resolve(),
        }
        _validate_audio_setup(args.piper, models)
        for call in dataset["calls"]:
            filename = f"{call['call_id']}.wav"
            audio_path = audio_dir / filename
            render_with_piper(
                args.piper,
                models[call["language"]],
                call["transcript"],
                audio_path,
                seed=args.seed,
                call_id=call["call_id"],
                interrupted=call["scenario"] == "genuine_shocked_caller",
            )
            call["audio_path"] = f"audio/{filename}"
            call["audio_rendered"] = True
            call["background_noise_added"] = True
            call["interrupted_audio"] = call["scenario"] == "genuine_shocked_caller"

        calls_by_id = {call["call_id"]: call for call in dataset["calls"]}
        for truth in dataset["ground_truth"]:
            if truth["item_type"] == "call":
                call = calls_by_id[truth["item_id"]]
                truth["features"].update(
                    {
                        "audio_rendered": call["audio_rendered"],
                        "background_noise_added": call["background_noise_added"],
                        "interrupted_audio": call["interrupted_audio"],
                    }
                )

    output_files = {
        "cell_sites": "cell_sites.json",
        "accounts": "accounts.jsonl",
        "devices": "devices.jsonl",
        "calls": "calls.jsonl",
        "app_reports": "app_reports.jsonl",
        "ground_truth": "ground_truth.jsonl",
    }
    for key, filename in output_files.items():
        path = output_dir / filename
        records = dataset[key]
        if path.suffix == ".json":
            path.write_text(
                json.dumps(records, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
        else:
            _write_jsonl(path, records)

    database_url = args.db_url
    if database_url:
        insert_dataset(database_url, dataset)
    else:
        database_path = output_dir / "dataset.sqlite3"
        insert_dataset(default_sqlite_url(database_path), dataset)

    metadata = {
        "seed": args.seed,
        "calls": args.calls,
        "reports": args.reports,
        "cell_sites": len(dataset["cell_sites"]),
        "scenarios": sorted(SCENARIO_LABELS),
        "audio_rendered": not args.no_audio,
        "database": "external_sqlalchemy_url" if args.db_url else "dataset.sqlite3",
        "is_synthetic": True,
    }
    (output_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Generated {args.calls} calls, {args.reports} reports, "
        f"{len(dataset['cell_sites'])} synthetic cell sites in {output_dir}"
    )
    return 0


def evaluate(args):
    from kibichi_api.scoring import GroupResult, combine

    dataset = generate_dataset(args.calls, reports=0, seed=args.seed)
    genuine_calls = [
        call for call in dataset["calls"] if call["label"] == "GENUINE"
    ]
    must_not_fail = [
        call
        for call in genuine_calls
        if call["scenario"] == "genuine_shocked_caller"
    ]
    if not genuine_calls or not must_not_fail:
        raise ValueError("The generated benchmark must include genuine and shocked-caller cases.")

    scores = {
        call["call_id"]: combine(
            {
                "location_consistency": GroupResult(
                    phi=0.0,
                    confidence=0.0,
                    available=True,
                ),
                "voice_consistency": GroupResult(
                    phi=0.0,
                    confidence=0.0,
                    available=False,
                ),
            }
        ).value
        for call in genuine_calls
    }
    protected = sum(
        score >= args.minimum_must_not_fail_score for score in scores.values()
    )
    protection_rate = protected / len(scores)
    minimum_must_not_fail = min(scores[call["call_id"]] for call in must_not_fail)
    print(
        json.dumps(
            {
                "benchmark": "synthetic-metadata-only-safety-baseline",
                "seed": args.seed,
                "genuine_cases": len(genuine_calls),
                "must_not_fail_cases": len(must_not_fail),
                "protection_rate": protection_rate,
                "minimum_must_not_fail_score": minimum_must_not_fail,
                "thresholds": {
                    "minimum_protection_rate": args.minimum_protection_rate,
                    "minimum_must_not_fail_score": args.minimum_must_not_fail_score,
                },
                "passed": (
                    protection_rate >= args.minimum_protection_rate
                    and minimum_must_not_fail >= args.minimum_must_not_fail_score
                ),
            },
            sort_keys=True,
            indent=2,
        )
    )
    if protection_rate < args.minimum_protection_rate:
        raise SystemExit("Synthetic emergency protection rate is below its required threshold.")
    if minimum_must_not_fail < args.minimum_must_not_fail_score:
        raise SystemExit("A must-not-fail synthetic case scored below its required floor.")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m synth",
        description="Generate deterministic fictional call/report training data.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    generate_parser = subparsers.add_parser("generate", help="generate a synthetic dataset")
    generate_parser.add_argument("--calls", type=int, default=500)
    generate_parser.add_argument("--reports", type=int, default=5000)
    generate_parser.add_argument("--seed", type=int, default=42)
    generate_parser.add_argument(
        "--output",
        default=os.environ.get("SYNTH_OUTPUT_DIR", "data/synthetic"),
    )
    generate_parser.add_argument(
        "--db-url",
        default=os.environ.get("SYNTH_DATABASE_URL") or None,
        help="SQLAlchemy URL; defaults to SQLite at <output>/dataset.sqlite3.",
    )
    generate_parser.add_argument(
        "--piper",
        default=os.environ.get("PIPER_EXECUTABLE", "piper"),
    )
    generate_parser.add_argument(
        "--bg-model",
        default=os.environ.get("PIPER_BG_MODEL", str(DEFAULT_BG_MODEL)),
    )
    generate_parser.add_argument(
        "--en-model",
        default=os.environ.get("PIPER_EN_MODEL", str(DEFAULT_EN_MODEL)),
    )
    generate_parser.add_argument(
        "--no-audio",
        action="store_true",
        help="skip Piper audio rendering (useful for tests and metadata-only runs).",
    )
    generate_parser.set_defaults(handler=generate)

    evaluate_parser = subparsers.add_parser(
        "evaluate",
        help="evaluate the synthetic metadata-only safety baseline",
    )
    evaluate_parser.add_argument("--calls", type=int, default=500)
    evaluate_parser.add_argument("--seed", type=int, default=42)
    evaluate_parser.add_argument("--minimum-protection-rate", type=float, default=0.995)
    evaluate_parser.add_argument("--minimum-must-not-fail-score", type=float, default=40)
    evaluate_parser.set_defaults(handler=evaluate)
    return parser


def main(argv=None):
    env_file = Path(".env")
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key, value = stripped.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"synth: {error}", file=sys.stderr)
        return 2
