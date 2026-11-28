import random

from ..scenarios import AttackSample, group


def generate(seed: int, count: int = 20) -> list[AttackSample]:
    rng = random.Random(seed + 37)
    samples = []
    for index in range(count):
        samples.append(
            AttackSample(
                attack="purchased aged-account simulation",
                index=index,
                groups={
                    "device_integrity": group(0.9 + rng.uniform(-0.1, 0.1), "device"),
                    "behaviour": group(0.35 + rng.uniform(-0.2, 0.2), "behaviour"),
                    "cross_source_corroboration": group(
                        0.45 + rng.uniform(-0.2, 0.2),
                        "cross-source",
                    ),
                    "report_quality": group(0.5 + rng.uniform(-0.2, 0.2), "report"),
                    "location_consistency": group(0.15 + rng.uniform(-0.2, 0.2), "location"),
                },
            )
        )
    return samples
