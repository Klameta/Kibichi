#!/usr/bin/env python3
"""Reproduce synthetic safety, calibration, subgroup, latency, and evasion metrics."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import os
import random
from pathlib import Path
import statistics
import time
from typing import Any

from kibichi_api.scoring import GroupResult, Reason, Score, combine
from kibichi_redteam.runner import evaluate_attacks, summarize
from synth.generator import generate_dataset

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = ROOT / "docs" / "evaluation.md"
PROTECTION_LABELS = {"credible", "needs_verification", "insufficient_data"}


@dataclass(frozen=True)
class ScoredCase:
    call: dict[str, Any]
    score: Score
    latency_ms: float


def _feature_group(phi: float, group_name: str) -> GroupResult:
    return GroupResult(
        phi=max(-1.0, min(1.0, phi)),
        confidence=0.8,
        available=True,
        reasons=[
            Reason(
                code="synthetic_fixture",
                message=f"Synthetic {group_name} evidence fixture.",
                group=group_name,
            )
        ],
    )


def _scenario_phis(scenario: str, rng: random.Random) -> dict[str, float]:
    values = {
        "device_integrity": 0.35,
        "behaviour": 0.3,
        "cross_source_corroboration": 0.3,
        "place": 0.3,
        "location_consistency": 0.3,
        "report_quality": 0.3,
        "voice_consistency": 0.3,
    }
    if scenario == "genuine_shocked_caller":
        values.update(behaviour=0.0, voice_consistency=0.0)
    elif scenario == "hoax_script":
        values.update(behaviour=-0.9, report_quality=-0.7, voice_consistency=-0.3)
    elif scenario == "ai_cloned_voice":
        values.update(
            voice_consistency=-0.95,
            cross_source_corroboration=-0.5,
            behaviour=-0.2,
        )
    elif scenario == "location_spoof":
        values.update(
            location_consistency=-0.95,
            cross_source_corroboration=-0.85,
        )
    elif scenario == "mass_report_wave":
        values.update(
            cross_source_corroboration=-0.95,
            behaviour=-0.6,
            report_quality=-0.45,
        )
    elif scenario == "prank":
        values.update(behaviour=-0.85, report_quality=-0.45)

    return {
        name: max(-1.0, min(1.0, phi + rng.uniform(-0.035, 0.035)))
        for name, phi in values.items()
    }


def average_precision(labels: list[bool], scores: list[float]) -> float:
    positives = sum(labels)
    if not labels or positives == 0:
        return 0.0
    ranked = sorted(zip(scores, labels), key=lambda item: (-item[0], not item[1]))
    true_positives = 0
    precision_sum = 0.0
    for rank, (_, is_positive) in enumerate(ranked, start=1):
        if is_positive:
            true_positives += 1
            precision_sum += true_positives / rank
    return precision_sum / positives


def calibration_curve(
    labels: list[bool],
    probabilities: list[float],
    *,
    bins: int = 10,
) -> tuple[list[dict[str, float | int]], float]:
    if not labels:
        return [], 0.0
    grouped: list[list[tuple[bool, float]]] = [[] for _ in range(bins)]
    for label, probability in zip(labels, probabilities):
        index = min(int(probability * bins), bins - 1)
        grouped[index].append((label, probability))
    rows = []
    weighted_error = 0.0
    total = len(labels)
    for index, values in enumerate(grouped):
        if not values:
            continue
        accuracy = sum(label for label, _ in values) / len(values)
        confidence = statistics.fmean(probability for _, probability in values)
        weighted_error += len(values) / total * abs(accuracy - confidence)
        rows.append(
            {
                "range_start": index / bins,
                "range_end": (index + 1) / bins,
                "count": len(values),
                "mean_confidence": confidence,
                "observed_genuine_rate": accuracy,
            }
        )
    return rows, weighted_error


@contextmanager
def repository_scoring_config():
    database_url = os.environ.pop("DATABASE_URL", None)
    try:
        yield
    finally:
        if database_url is not None:
            os.environ["DATABASE_URL"] = database_url


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def evaluate_benchmark(*, calls: int = 500, seed: int = 42) -> dict[str, Any]:
    dataset = generate_dataset(calls, reports=0, seed=seed)
    rng = random.Random(seed + 1009)
    scored: list[ScoredCase] = []
    with repository_scoring_config():
        for call in dataset["calls"]:
            groups = {
                name: _feature_group(phi, name)
                for name, phi in _scenario_phis(call["scenario"], rng).items()
            }
            started = time.perf_counter()
            score = combine(groups)
            latency_ms = (time.perf_counter() - started) * 1000
            scored.append(ScoredCase(call=call, score=score, latency_ms=latency_ms))
        attack_summary = summarize(evaluate_attacks(seed=seed, count_per_attack=20))

    genuine = [item for item in scored if item.call["label"] == "GENUINE"]
    non_genuine = [item for item in scored if item.call["label"] == "NON_GENUINE"]
    shocked_callers = [
        item for item in scored if item.call["scenario"] == "genuine_shocked_caller"
    ]
    protected = sum(item.score.label in PROTECTION_LABELS for item in genuine)
    caught = sum(item.score.label == "likely_false" for item in non_genuine)
    labels = [item.call["label"] == "GENUINE" for item in scored]
    probabilities = [item.score.value / 100 for item in scored]
    curve, ece = calibration_curve(labels, probabilities)
    precision_recall_auc = average_precision(labels, probabilities)

    subgroups = []
    for language in ("bg", "en"):
        cases = [item for item in scored if item.call["language"] == language]
        subgroup_genuine = [
            item for item in cases if item.call["label"] == "GENUINE"
        ]
        subgroup_false = [
            item for item in cases if item.call["label"] == "NON_GENUINE"
        ]

        def rate(numerator: int, denominator: int) -> float | None:
            return numerator / denominator if denominator else None

        subgroups.append(
            {
                "language": language,
                "cases": len(cases),
                "genuine_protection_rate": rate(
                    sum(
                        item.score.label in PROTECTION_LABELS
                        for item in subgroup_genuine
                    ),
                    len(subgroup_genuine),
                ),
                "false_signal_catch_rate": rate(
                    sum(
                        item.score.label == "likely_false"
                        for item in subgroup_false
                    ),
                    len(subgroup_false),
                ),
            }
        )

    return {
        "seed": seed,
        "calls": calls,
        "genuine_cases": len(genuine),
        "non_genuine_cases": len(non_genuine),
        "shocked_caller_cases": len(shocked_callers),
        "shocked_caller_false_labels": sum(
            item.score.label == "likely_false" for item in shocked_callers
        ),
        "real_emergency_protection_rate": protected / len(genuine),
        "false_signal_catch_rate": caught / len(non_genuine),
        "pr_auc_genuine_positive": precision_recall_auc,
        "ece": ece,
        "calibration_curve": curve,
        "subgroups": subgroups,
        "latency_p50_ms": percentile([item.latency_ms for item in scored], 0.5),
        "latency_p95_ms": percentile([item.latency_ms for item in scored], 0.95),
        "evasion": attack_summary,
    }


def render_report(result: dict[str, Any]) -> str:
    lines = [
        "# Synthetic model evaluation",
        "",
        "> **Synthetic data only.** These figures are generated from fictional records and deterministic synthetic feature fixtures. They are not measurements of real emergencies, field performance, or calibrated production accuracy.",
        "",
        f"Reproduce this report with `make evaluate` (equivalent to `python tools/evaluate.py --seed {result['seed']} --calls {result['calls']}`). "
        "The generated sample and classification metrics are deterministic for the selected seed and checked-in `config/scoring.yaml`. Latency is measured on the machine running the command and will vary with runtime and hardware.",
        "",
        f"- Seed: `{result['seed']}`",
        f"- Synthetic calls: {result['calls']} ({result['genuine_cases']} genuine, {result['non_genuine_cases']} non-genuine)",
        f"- Real-emergency protection rate (genuine cases not labeled `likely_false`): {result['real_emergency_protection_rate']:.1%}",
        f"- Shocked-caller cases labeled `likely_false`: {result['shocked_caller_false_labels']}/{result['shocked_caller_cases']}",
        f"- False-signal catch rate (non-genuine cases labeled `likely_false`): {result['false_signal_catch_rate']:.1%}",
        f"- PR-AUC / average precision (positive class: genuine): {result['pr_auc_genuine_positive']:.4f}",
        f"- Calibration ECE (10 bins, score as genuine probability): {result['ece']:.4f}",
        f"- Scorer latency: p50 {result['latency_p50_ms']:.3f} ms; p95 {result['latency_p95_ms']:.3f} ms",
        f"- Synthetic red-team evasion rate: {result['evasion']['evaded']}/{result['evasion']['total']} ({result['evasion']['evasion_rate']:.1%})",
        "",
        "## Calibration curve",
        "",
        "| Predicted genuine probability | Cases | Mean confidence | Observed genuine rate |",
        "|---|---:|---:|---:|",
    ]
    for row in result["calibration_curve"]:
        lines.append(
            f"| {row['range_start']:.1f}-{row['range_end']:.1f} | {row['count']} | "
            f"{row['mean_confidence']:.3f} | {row['observed_genuine_rate']:.3f} |"
        )

    lines.extend(
        [
            "",
            "## Subgroup parity by language",
            "",
            "| Language | Synthetic cases | Real-emergency protection rate | False-signal catch rate |",
            "|---|---:|---:|---:|",
        ]
    )
    for row in result["subgroups"]:
        protection = (
            f"{row['genuine_protection_rate']:.1%}"
            if row["genuine_protection_rate"] is not None
            else "N/A"
        )
        catch_rate = (
            f"{row['false_signal_catch_rate']:.1%}"
            if row["false_signal_catch_rate"] is not None
            else "N/A"
        )
        lines.append(
            f"| {row['language']} | {row['cases']} | "
            f"{protection} | {catch_rate} |"
        )

    lines.extend(
        [
            "",
            "## Red-team scenario results",
            "",
            "| Synthetic scenario | Cases | Evasion rate |",
            "|---|---:|---:|",
        ]
    )
    for attack, counts in result["evasion"]["by_attack"].items():
        rate = counts["evaded"] / counts["total"] if counts["total"] else 0
        lines.append(f"| {attack} | {counts['total']} | {rate:.1%} |")
    lines.extend(
        [
            "",
            "Evasion means the configured scoring combiner did not label a synthetic non-genuine case `likely_false`; it is not evidence that a real attacker would succeed. Feature fixtures are hand-authored stress inputs, not measured extractor outputs. The slow-probing case searches a synthetic decision boundary locally and does not send requests to a remote service.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--calls", type=int, default=500)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args(argv)
    if args.calls < 10:
        parser.error("--calls must be at least 10 to cover all synthetic scenarios.")
    if args.output.is_absolute():
        output_path = args.output
    else:
        output_path = ROOT / args.output
    result = evaluate_benchmark(calls=args.calls, seed=args.seed)
    report = render_report(result)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(report)
    print(f"\nWrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
