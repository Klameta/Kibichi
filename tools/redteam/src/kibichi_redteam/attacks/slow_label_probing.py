from ..scenarios import AttackSample, group


def generate(seed: int, count: int = 20) -> list[AttackSample]:
    del seed
    samples = []
    for index in range(count):
        # A deterministic low-rate boundary search against synthetic local inputs.
        phi = -1 + (2 * index / max(count - 1, 1))
        samples.append(
            AttackSample(
                attack="slow synthetic label-boundary probing",
                index=index,
                groups={
                    "device_integrity": group(phi, "device"),
                    "report_quality": group(0.15, "report"),
                    "behaviour": group(-0.1, "behaviour"),
                },
            )
        )
    return samples
