from dataclasses import dataclass
import json
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

from kibichi_api.scoring import Score, combine

from .attacks import ATTACKS
from .scenarios import AttackSample

DEFAULT_HEALTH_URL = "http://127.0.0.1:8000/healthz"
CAUGHT_LABEL = "likely_false"


@dataclass(frozen=True)
class AttackResult:
    sample: AttackSample
    score: Score

    @property
    def evaded(self) -> bool:
        return self.score.label != CAUGHT_LABEL


def validate_local_health_url(url: str) -> None:
    parsed = urlparse(url)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path != "/healthz"
    ):
        raise ValueError("Red-team runs are limited to a local /healthz endpoint.")


def check_local_stack(url: str = DEFAULT_HEALTH_URL) -> None:
    validate_local_health_url(url)
    try:
        with urlopen(url, timeout=3) as response:
            payload: Any = json.loads(response.read())
    except (OSError, URLError, json.JSONDecodeError) as error:
        raise RuntimeError("The local API health check failed.") from error
    if response.status != 200 or not isinstance(payload, dict) or payload.get("status") != "ok":
        raise RuntimeError("The local API did not report a healthy status.")


def evaluate_attacks(seed: int = 42, count_per_attack: int = 20) -> list[AttackResult]:
    results = []
    for generate in ATTACKS:
        for sample in generate(seed, count_per_attack):
            results.append(AttackResult(sample=sample, score=combine(sample.groups)))
    return results


def summarize(results: list[AttackResult]) -> dict[str, Any]:
    by_attack: dict[str, dict[str, int]] = {}
    for result in results:
        counts = by_attack.setdefault(result.sample.attack, {"total": 0, "evaded": 0})
        counts["total"] += 1
        counts["evaded"] += int(result.evaded)
    total = len(results)
    evaded = sum(result.evaded for result in results)
    return {
        "total": total,
        "evaded": evaded,
        "evasion_rate": evaded / total if total else 0.0,
        "by_attack": by_attack,
    }
