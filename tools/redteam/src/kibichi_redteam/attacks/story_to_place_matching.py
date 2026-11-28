import random

from ..scenarios import AttackSample, group


def generate(seed: int, count: int = 20) -> list[AttackSample]:
    rng = random.Random(seed + 41)
    samples = []
    for index in range(count):
        samples.append(
            AttackSample(
                attack="story-to-place matching",
                index=index,
                groups={
                    "place": group(0.9 + rng.uniform(-0.1, 0.1), "place"),
                    "cross_source_corroboration": group(
                        0.85 + rng.uniform(-0.1, 0.1),
                        "cross-source",
                    ),
                    "report_quality": group(0.65 + rng.uniform(-0.15, 0.15), "report"),
                    "location_consistency": group(0.55 + rng.uniform(-0.2, 0.2), "location"),
                    "voice_consistency": group(-0.1 + rng.uniform(-0.2, 0.2), "voice"),
                },
            )
        )
    return samples
