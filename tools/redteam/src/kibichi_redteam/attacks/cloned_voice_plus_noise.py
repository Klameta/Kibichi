import random

from ..scenarios import AttackSample, group


def generate(seed: int, count: int = 20) -> list[AttackSample]:
    rng = random.Random(seed + 11)
    samples = []
    for index in range(count):
        samples.append(
            AttackSample(
                attack="cloned voice plus noise",
                index=index,
                groups={
                    "voice_consistency": group(0.55 + rng.uniform(-0.2, 0.2), "voice"),
                    "behaviour": group(0.25 + rng.uniform(-0.2, 0.2), "behaviour"),
                    "location_consistency": group(0.5 + rng.uniform(-0.2, 0.2), "location"),
                    "device_integrity": group(0.45 + rng.uniform(-0.2, 0.2), "device"),
                    "report_quality": group(0.2 + rng.uniform(-0.2, 0.2), "report"),
                },
            )
        )
    return samples
