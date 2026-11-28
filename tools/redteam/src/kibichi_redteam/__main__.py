import argparse
import sys

from .runner import (
    DEFAULT_HEALTH_URL,
    check_local_stack,
    evaluate_attacks,
    summarize,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m kibichi_redteam",
        description="Run fixed-seed synthetic attacks against the local scoring image.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--count-per-attack", type=int, default=20)
    parser.add_argument("--health-url", default=DEFAULT_HEALTH_URL)
    args = parser.parse_args(argv)
    if not 1 <= args.count_per_attack <= 100:
        parser.error("--count-per-attack must be between 1 and 100.")
    try:
        check_local_stack(args.health_url)
        results = evaluate_attacks(args.seed, args.count_per_attack)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"redteam: {error}", file=sys.stderr)
        return 2
    summary = summarize(results)
    print("Synthetic-only attacks; no report is submitted or changed.")
    print(f"Seed: {args.seed}; cases per script: {args.count_per_attack}")
    for attack, counts in summary["by_attack"].items():
        rate = counts["evaded"] / counts["total"]
        print(
            f"{attack}: {counts['evaded']}/{counts['total']} evaded "
            f"({rate:.1%})"
        )
    print(
        "Synthetic evasion rate: "
        f"{summary['evaded']}/{summary['total']} "
        f"({summary['evasion_rate']:.1%})"
    )
    print("Evasion means the configured scorer did not label the synthetic case likely_false.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
