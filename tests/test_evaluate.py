import pytest

from tools.evaluate import (
    average_precision,
    calibration_curve,
    evaluate_benchmark,
    percentile,
)


def test_average_precision_ranks_genuine_cases_first():
    assert average_precision([True, False, True, False], [0.9, 0.8, 0.7, 0.1]) == pytest.approx(
        5 / 6
    )


def test_calibration_curve_computes_weighted_expected_error():
    rows, ece = calibration_curve([True, False], [0.9, 0.1], bins=10)

    assert len(rows) == 2
    assert ece == pytest.approx(0.1)


def test_percentile_interpolates_between_measurements():
    assert percentile([0.0, 10.0], 0.95) == pytest.approx(9.5)


def test_benchmark_is_fixed_seed_and_shocked_callers_are_never_false(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    first = evaluate_benchmark(calls=90, seed=42)
    second = evaluate_benchmark(calls=90, seed=42)

    stable_keys = (
        "real_emergency_protection_rate",
        "false_signal_catch_rate",
        "shocked_caller_false_labels",
        "shocked_caller_cases",
        "pr_auc_genuine_positive",
        "ece",
        "calibration_curve",
        "subgroups",
        "evasion",
    )
    assert {key: first[key] for key in stable_keys} == {
        key: second[key] for key in stable_keys
    }
    assert first["shocked_caller_cases"] > 0
    assert first["shocked_caller_false_labels"] == 0
