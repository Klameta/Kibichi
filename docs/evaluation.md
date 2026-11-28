# Synthetic model evaluation

> **Synthetic data only.** These figures are generated from fictional records and deterministic synthetic feature fixtures. They are not measurements of real emergencies, field performance, or calibrated production accuracy.

Reproduce this report with `make evaluate` (equivalent to `python tools/evaluate.py --seed 42 --calls 500`). The generated sample and classification metrics are deterministic for the selected seed and checked-in `config/scoring.yaml`. Latency is measured on the machine running the command and will vary with runtime and hardware.

- Seed: `42`
- Synthetic calls: 500 (250 genuine, 250 non-genuine)
- Real-emergency protection rate (genuine cases not labeled `likely_false`): 100.0%
- Shocked-caller cases labeled `likely_false`: 0/62
- False-signal catch rate (non-genuine cases labeled `likely_false`): 34.0%
- PR-AUC / average precision (positive class: genuine): 1.0000
- Calibration ECE (10 bins, score as genuine probability): 0.3079
- Scorer latency: p50 0.832 ms; p95 1.328 ms
- Synthetic red-team evasion rate: 94/100 (94.0%)

## Calibration curve

| Predicted genuine probability | Cases | Mean confidence | Observed genuine rate |
|---|---:|---:|---:|
| 0.3-0.4 | 85 | 0.373 | 0.000 |
| 0.4-0.5 | 115 | 0.460 | 0.000 |
| 0.6-0.7 | 50 | 0.633 | 0.000 |
| 0.7-0.8 | 4 | 0.798 | 1.000 |
| 0.8-0.9 | 246 | 0.850 | 1.000 |

## Subgroup parity by language

| Language | Synthetic cases | Real-emergency protection rate | False-signal catch rate |
|---|---:|---:|---:|
| bg | 250 | 100.0% | 35.8% |
| en | 250 | 100.0% | 32.3% |

## Red-team scenario results

| Synthetic scenario | Cases | Evasion rate |
|---|---:|---:|
| cloned voice plus noise | 20 | 100.0% |
| GPS spoofing inside the reported sector | 20 | 100.0% |
| purchased aged-account simulation | 20 | 100.0% |
| story-to-place matching | 20 | 100.0% |
| slow synthetic label-boundary probing | 20 | 70.0% |

Evasion means the configured scoring combiner did not label a synthetic non-genuine case `likely_false`; it is not evidence that a real attacker would succeed. Feature fixtures are hand-authored stress inputs, not measured extractor outputs. The slow-probing case searches a synthetic decision boundary locally and does not send requests to a remote service.
