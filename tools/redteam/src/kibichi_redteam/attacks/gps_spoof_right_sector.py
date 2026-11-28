import random

from ..scenarios import AttackSample, group


def generate(seed: int, count: int = 20) -> list[AttackSample]:
    rng = random.Random(seed + 23)
    samples = []
    for index in range(count):
        samples.append(
            AttackSample(
                attack="GPS spoofing inside the reported sector",
                index=index,
                groups={
                    "location_consistency": group(0.9 + rng.uniform(-0.1, 0.1), "location"),
                    "cross_source_corroboration": group(
                        0.85 + rng.uniform(-0.1, 0.1),
                        "cross-source",
                    ),
                    "place": group(0.7 + rng.uniform(-0.15, 0.15), "place"),
                    "device_integrity": group(0.2 + rng.uniform(-0.2, 0.2), "device"),
                    "behaviour": group(-0.15 + rng.uniform(-0.15, 0.15), "behaviour"),
                },
            )
        )
    return samples
