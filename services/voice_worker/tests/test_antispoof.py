import base64
from io import BytesIO
import json
import math
import time

import fakeredis
import numpy as np
import soundfile as sf

from voice_worker.antispoof import (
    AntiSpoofAnalyzer,
    MockAntiSpoofModel,
    _smooth,
    process_stream_entry,
    resample_mono,
    run_consumer,
    slice_windows,
)


def _configuration(**overrides):
    configuration = {
        "temperature": 1.0,
        "spoof_class_index": 1,
        "smoothing_alpha": 0.25,
        "sample_rate": 16000,
        "window_seconds": 4,
        "hop_seconds": 2,
        "inference_timeout_seconds": 1.0,
        "input_name": None,
    }
    configuration.update(overrides)
    return configuration


def test_window_slicing_uses_four_second_frames_and_two_second_hops():
    waveform = np.arange(6 * 16000, dtype=np.float32)

    windows = slice_windows(waveform)

    assert len(windows) == 3
    assert all(window.shape == (4 * 16000,) for window in windows)
    np.testing.assert_array_equal(windows[0], waveform[: 4 * 16000])
    np.testing.assert_array_equal(windows[1][: 4 * 16000], waveform[2 * 16000 :])
    assert np.all(windows[2][2 * 16000 :] == 0)


def test_short_audio_is_zero_padded_and_stereo_is_downmixed():
    stereo = np.ones((8000, 2), dtype=np.float32) * 0.25
    waveform = resample_mono(stereo, source_rate=16000)
    windows = slice_windows(waveform)

    assert len(windows) == 1
    assert np.allclose(windows[0][:8000], 0.25)
    assert np.all(windows[0][8000:] == 0)


def test_audio_resampling_returns_mono_at_16khz():
    source = np.sin(np.linspace(0, 20 * np.pi, 44100, dtype=np.float32))

    result = resample_mono(source, source_rate=44100)

    assert result.dtype == np.float32
    assert result.shape == (16000,)


def test_aggregate_uses_configured_exponential_smoothing():
    assert np.isclose(_smooth([0.2, 0.8], alpha=0.25), 0.35)


def test_analyzer_temperature_scales_window_logits_and_emits_uncertain_reason():
    analyzer = AntiSpoofAnalyzer(
        model=MockAntiSpoofModel((0.0, 2.0)),
        configuration=_configuration(temperature=2.0),
    )
    result = analyzer.analyze(np.ones(4 * 16000, dtype=np.float32), 16000)

    assert result.available is True
    assert len(result.spoof_probabilities) == 1
    assert result.spoof_probabilities[0] > 0.5
    assert np.isclose(result.spoof_probabilities[0], 1 / (1 + math.exp(-1)))
    assert result.aggregate_probability == result.spoof_probabilities[0]
    assert result.phi == 1 - 2 * result.aggregate_probability
    assert result.reason.startswith("synthetic voice likelihood: ")
    assert "not a certainty" in result.reason
    assert "100.0%" not in result.reason


def test_inference_timeout_returns_unavailable():
    class SlowModel:
        def predict_logits(self, waveform):
            time.sleep(0.01)
            return np.array([0.0, 1.0])

    analyzer = AntiSpoofAnalyzer(
        model=SlowModel(),
        configuration=_configuration(inference_timeout_seconds=0.001),
    )
    result = analyzer.analyze(np.ones(4 * 16000, dtype=np.float32), 16000)

    assert result.available is False
    assert result.aggregate_probability is None
    assert result.phi == 0
    assert "timed out" in result.error


def test_model_failure_returns_unavailable_instead_of_raising():
    class BrokenModel:
        def predict_logits(self, waveform):
            raise RuntimeError("model failed")

    analyzer = AntiSpoofAnalyzer(
        model=BrokenModel(),
        configuration=_configuration(),
    )
    result = analyzer.analyze(np.ones(4 * 16000, dtype=np.float32), 16000)

    assert result.available is False
    assert result.phi == 0
    assert result.spoof_probabilities == []
    assert "not estimated" in result.reason


def test_redis_stream_entry_publishes_analysis_result():
    audio_file = BytesIO()
    sf.write(audio_file, np.zeros(4 * 16000, dtype=np.float32), 16000, format="WAV")
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    analyzer = AntiSpoofAnalyzer(
        model=MockAntiSpoofModel((0.0, 1.0)),
        configuration=_configuration(),
    )

    payload = process_stream_entry(
        redis_client,
        analyzer,
        "1-0",
        {
            "signal_id": "signal-1",
            "audio_wav_b64": base64.b64encode(audio_file.getvalue()).decode("ascii"),
        },
        result_stream="voice.antispoof.results",
    )

    entries = redis_client.xrange("voice.antispoof.results")
    assert payload["available"] is True
    assert len(entries) == 1
    assert json.loads(entries[0][1]["result"])["signal_id"] == "signal-1"


def test_stream_consumer_publishes_and_acknowledges_processed_entries():
    class StopConsumer(Exception):
        pass

    class FakeRedis:
        def __init__(self, fields):
            self.fields = fields
            self.reads = 0
            self.acknowledged = []
            self.results = []

        def xgroup_create(self, *args, **kwargs):
            return None

        def xreadgroup(self, *args, **kwargs):
            self.reads += 1
            if self.reads == 1:
                return [("voice.audio", [("1-0", self.fields)])]
            raise StopConsumer

        def xadd(self, stream, fields):
            self.results.append((stream, fields))

        def xack(self, stream, group, message_id):
            self.acknowledged.append((stream, group, message_id))

    audio_file = BytesIO()
    sf.write(audio_file, np.zeros(4 * 16000, dtype=np.float32), 16000, format="WAV")
    redis_client = FakeRedis(
        {
            "signal_id": "signal-2",
            "audio_wav_b64": base64.b64encode(audio_file.getvalue()).decode("ascii"),
        }
    )
    analyzer = AntiSpoofAnalyzer(
        model=MockAntiSpoofModel((0.0, 1.0)),
        configuration=_configuration(),
    )

    try:
        run_consumer(redis_client, analyzer, block_ms=1)
    except StopConsumer:
        pass

    assert redis_client.acknowledged == [
        ("voice.audio", "voice-antispoof", "1-0")
    ]
    assert redis_client.results[0][0] == "voice.antispoof.results"
