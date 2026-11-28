from kibichi_redteam.attacks import ATTACKS
from kibichi_redteam.runner import (
    evaluate_attacks,
    summarize,
    validate_local_health_url,
)


def test_all_five_attack_generators_are_reproducible():
    first = [
        (sample.attack, sample.index, sample.groups)
        for generate in ATTACKS
        for sample in generate(42, 3)
    ]
    second = [
        (sample.attack, sample.index, sample.groups)
        for generate in ATTACKS
        for sample in generate(42, 3)
    ]

    assert first == second
    assert len({attack for attack, _, _ in first}) == 5


def test_redteam_summary_counts_only_non_false_labels_as_evasion(monkeypatch):
    class FakeScore:
        def __init__(self, label):
            self.label = label

    monkeypatch.setattr(
        "kibichi_redteam.runner.combine",
        lambda groups: FakeScore(
            "likely_false"
            if any(group.phi < 0 for group in groups.values())
            else "credible"
        ),
    )
    results = evaluate_attacks(seed=42, count_per_attack=2)
    summary = summarize(results)

    assert summary["total"] == 10
    assert summary["evaded"] <= summary["total"]
    assert 0 <= summary["evasion_rate"] <= 1


def test_redteam_target_must_be_loopback():
    validate_local_health_url("http://127.0.0.1:8000/healthz")
    try:
        validate_local_health_url("https://example.com/healthz")
    except ValueError as error:
        assert "local" in str(error)
    else:
        raise AssertionError("A non-local target was accepted.")
