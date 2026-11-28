from dataclasses import dataclass
from typing import Callable

from kibichi_api.scoring import GroupResult


@dataclass(frozen=True)
class AttackSample:
    attack: str
    index: int
    groups: dict[str, GroupResult]


def group(phi: float, code: str) -> GroupResult:
    return GroupResult(
        phi=max(-1.0, min(1.0, phi)),
        confidence=1.0,
        available=True,
        reasons=[],
    )


AttackGenerator = Callable[[int, int], list[AttackSample]]
