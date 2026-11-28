# Voice anti-spoof worker

The voice worker resamples input audio to mono 16 kHz, analyzes 4-second
windows every 2 seconds, temperature-scales the model's spoof logits, and
smooths the window probabilities with the configured exponential moving
average. `phi` is `1 - 2 * smoothed_spoof_probability`, so stronger synthetic
voice evidence is negative. The reason is phrased as a likelihood estimate and
does not claim certainty.

## Model and calibration

Set `MODEL_PATH` to an ONNX anti-spoof model available to the worker. Compose
mounts the repository's `models/` directory read-only at `/app/models`; the
default path is `/app/models/antispoof.onnx`. The model accepts a 16 kHz
float32 waveform with batch and optional mono-channel dimensions, and returns
raw class logits. `spoof_class_index` selects the spoof class. ONNX Runtime is
configured for the CPU provider with two intra-op threads and one inter-op
thread. Model weights are not bundled in this repository.

Temperature, window/hop lengths, smoothing factor, inference timeout, class
index, and stream names are in `config/antispoof.yaml`. Temperature scaling
must be calibrated on a held-out labeled set before operational use. Missing
models, inference errors, and timeouts produce `available: false`, `phi: 0`,
and no spoof estimate.

## Redis Stream contract

The consumer group reads `voice.audio` by default. Each entry contains
`signal_id` and `audio_wav_b64` (a base64-encoded WAV file). It writes a JSON
`result` field to `voice.antispoof.results` containing `available`, `phi`,
`spoof_probabilities`, `aggregate_probability`, and `reason`; it acknowledges
the input after publishing the result. The stream and consumer-group names
can be changed in the YAML configuration.

## Running and benchmarking

Install the worker, then start `python -m voice_worker` with `REDIS_URL` and
`MODEL_PATH` configured. For local tests, `MockAntiSpoofModel` supplies logits
without requiring ONNX weights:

```sh
python -m pip install -e "services/voice_worker[test]"
python -m pytest services/voice_worker/tests
python services/voice_worker/scripts/benchmark_antispoof.py --mock --duration-seconds 10
```

Use `--mock` for a no-weights smoke benchmark. Otherwise the benchmark uses
`MODEL_PATH` and reports real-time factor (processing duration divided by
audio duration); an RTF below 1 means processing completed faster than
playback. It generates a tone unless `--audio path/to/file.wav` is provided.

## Streaming ASR and transcript evidence

The worker also reads `voice.audio` in its own Redis consumer group, so ASR
and anti-spoof processing do not compete for stream entries. Audio entries use
the same `signal_id` and base64 WAV fields; stream chunking is buffered into
two-second mono 16 kHz frames. Mark the final entry for a signal with
`final=true` to flush its tail and release per-signal state. `faster-whisper`
runs the `small` model with CPU-only int8 inference and automatic language
detection (including Bulgarian and English). Silero VAD gates transcription.
Set `ASR_MODEL_PATH` to `small`
to use the model name or to a local faster-whisper model directory for offline
inference. Model weights are not bundled. The worker emits `available: false`
and neutral coherence evidence if ASR/VAD initialization or inference fails.

Each recognized partial is published as JSON on
`transcript:{signal_id}`. It includes the partial and cumulative text, detected
language, a top-priority life-threat override, OSM gazetteer place-name matches,
rule-extracted street addresses, and descriptive speech rate, pause ratio, and
repetition features. The English and Bulgarian life-threat phrases come from
`config/lifethreat.yaml` and are checked against every partial. Place names are
loaded from the `osm_names` lists in H3-indexed `place_profiles`; apply the
latest Alembic migrations and run `tools/ingest_places.py` to populate them.
OSM data remains locally sourced and retains its existing ODbL attribution.

Hesitation, interruptions, pauses, and repeated words are never negative by
themselves: their coherence contribution is zero. Detected fillers and
stuttered/repeated adjacent words also suppress the script-like contribution,
protecting the synthetic shocked-caller examples. A negative `script-like`
contribution is possible only when both an independent `tts_like_prosody`
indicator is supplied on the trusted internal audio stream and the transcript
matches a prior, distinct signal in the Redis transcript history. That history
is bounded to 100 entries and expires after seven days by default. Synthetic
shocked-caller audio is treated as genuine-labeled training data, and
incoherence alone cannot make its coherence score negative.
