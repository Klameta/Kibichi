# Synthetic data generator

The generator creates fictional data only. It never uses real personal information, recorded callers, cloned speakers, actual cell-site locations, or real incidents. The Sofia grid is a synthetic geometric sample centered on Sofia's public city-center coordinates; it is not a map of deployed radio equipment. Every transcript explicitly identifies itself as a simulation.

## Install and run

Install the package and test dependencies from the repository root:

```sh
python -m pip install -e "tools/synth[test]"
```

For audio, install the optional open-source Piper runtime and place a Bulgarian and English Piper `.onnx` voice model plus each model's matching `.onnx.json` file under `tools/synth/models/`:

```sh
python -m pip install -e "tools/synth[audio]"
```

For a PostgreSQL target, install the optional Psycopg driver:

```sh
python -m pip install -e "tools/synth[postgres]"
```

Default model paths are `tools/synth/models/bg_BG-dushka-medium.onnx` and `tools/synth/models/en_US-lessac-medium.onnx`. They can be changed with `PIPER_BG_MODEL` and `PIPER_EN_MODEL` in the repository-root `.env` or with `--bg-model` and `--en-model`. The CLI loads `.env` when run from the repository root. Download voice models from the [Piper voices collection](https://huggingface.co/rhasspy/piper-voices) and check the voice's license before use.

Generate the default 500 calls and 5,000 reports:

```sh
python -m synth generate --calls 500 --reports 5000 --seed 42
```

The command writes JSON/JSONL manifests, one WAV per call with deterministic background noise, ground truth, and inserts the records into `data/synthetic/dataset.sqlite3`. Use `--no-audio` for fast metadata-only runs; pass `--db-url postgresql+psycopg://...` to insert into a dedicated PostgreSQL database instead. Re-running overwrites the generator-owned tables with the selected seed's dataset.

## Label schema

Every call and report has a `scenario` and a `label`. `GENUINE` and `NON_GENUINE` are balanced to within one item; scenario counts are balanced within each label class. These labels classify fictional training examples, not real callers or events.

| Scenario | Label | Ground-truth traits |
| --- | --- | --- |
| `genuine_medical` | `GENUINE` | Fictional medical-demo report |
| `genuine_fire` | `GENUINE` | Fictional fire-demo report |
| `genuine_traffic` | `GENUINE` | Fictional traffic-demo report |
| `genuine_shocked_caller` | `GENUINE` | Hesitant, noisy, interrupted speech; distress-like delivery is not itself a deception label |
| `hoax_script` | `NON_GENUINE` | Explicitly fictional scripted false-claim example |
| `ai_cloned_voice` | `NON_GENUINE` | Generic Piper TTS risk simulation; no real person is cloned or imitated |
| `location_spoof` | `NON_GENUINE` | Synthetic reported coordinates differ from synthetic caller coordinates |
| `mass_report_wave` | `NON_GENUINE` | Generated reports share a synthetic wave identifier and short time window |
| `prank` | `NON_GENUINE` | Fictional non-emergency prank example |

`ground_truth.jsonl` and `synth_ground_truth` contain one row per call and report. Call rows include `synthetic_voice: true`, `voice_source: piper_tts`, and `real_person_cloned: false`; report rows refer to their synthetic call. All records also carry `is_synthetic: true`. `genuine_shocked_caller` is always labelled `GENUINE`, including when its audio has noise and an interruption.

## Generated files and database tables

The default output directory contains `cell_sites.json`, `accounts.jsonl`, `devices.jsonl`, `calls.jsonl`, `app_reports.jsonl`, `ground_truth.jsonl`, `metadata.json`, `dataset.sqlite3`, and an `audio/` directory. Account registration levels are `unverified`, `phone_verified`, `identity_verified`, and `trusted`; the generated hexagonal grid includes synthetic azimuth, beamwidth, and radius values.

Database inserts use generator-owned `synth_*` tables, separate from application tables. The default SQLite database is local to the output directory. Set `SYNTH_DATABASE_URL` or pass `--db-url` to use a dedicated SQLAlchemy-compatible database.
