from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path
from threading import Timer
import time
from typing import Any, Protocol

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
import yaml

from kibichi_observability import (
    record_extractor_run,
    record_extractor_timeout,
    safe_span,
    update_queue_depth,
)

SAMPLE_RATE = 16000
_CONFIG_DIRECTORY = next(
    (
        parent / "config"
        for parent in Path(__file__).resolve().parents
        if (parent / "config" / "antispoof.yaml").is_file()
    ),
    Path.cwd() / "config",
)
CONFIG_PATH = _CONFIG_DIRECTORY / "antispoof.yaml"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AntiSpoofResult:
    available: bool
    spoof_probabilities: list[float]
    aggregate_probability: float | None
    phi: float
    reason: str
    error: str | None = None


class AntiSpoofModel(Protocol):
    def predict_logits(self, waveform: np.ndarray) -> Any: ...


class OnnxAntiSpoofModel:
    def __init__(self, model_path: str, input_name: str | None = None):
        import onnxruntime as ort

        self.ort = ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            model_path,
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        model_inputs = self.session.get_inputs()
        input_names = [item.name for item in model_inputs]
        if not input_names:
            raise ValueError("Anti-spoofing model has no input tensors.")
        self.input_name = input_name or input_names[0]
        if self.input_name not in input_names:
            raise ValueError(f"Model input {self.input_name!r} does not exist.")
        self.input_rank = len(model_inputs[input_names.index(self.input_name)].shape)

    def predict_logits(
        self,
        waveform: np.ndarray,
        *,
        timeout_seconds: float,
    ) -> np.ndarray:
        if self.input_rank == 3:
            model_input = waveform[np.newaxis, np.newaxis, :]
        elif self.input_rank == 2:
            model_input = waveform[np.newaxis, :]
        elif self.input_rank == 1:
            model_input = waveform
        else:
            raise ValueError("Model input must have one, two, or three dimensions.")
        run_options = self.ort.RunOptions()
        timeout = Timer(
            timeout_seconds,
            setattr,
            args=(run_options, "terminate", True),
        )
        timeout.daemon = True
        timeout.start()
        try:
            outputs = self.session.run(
                None,
                {self.input_name: model_input.astype(np.float32)},
                run_options=run_options,
            )
            if run_options.terminate:
                raise TimeoutError("Anti-spoofing inference timed out.")
        except Exception as error:
            if run_options.terminate:
                raise TimeoutError("Anti-spoofing inference timed out.") from error
            raise
        finally:
            timeout.cancel()
        if not outputs:
            raise ValueError("Anti-spoofing model returned no output tensors.")
        return np.asarray(outputs[0], dtype=np.float64)


class MockAntiSpoofModel:
    """Deterministic logits-only model for tests and local development."""

    def __init__(self, logits: Any = (0.0, 1.0)):
        self.logits = np.asarray(logits, dtype=np.float64)

    def predict_logits(self, waveform: np.ndarray) -> np.ndarray:
        return self.logits.copy()


def _load_config() -> dict[str, Any]:
    configuration = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(configuration, dict):
        raise ValueError("Anti-spoof configuration must be a YAML mapping.")
    temperature = configuration.get("temperature")
    alpha = configuration.get("smoothing_alpha")
    if (
        not isinstance(temperature, (int, float))
        or isinstance(temperature, bool)
        or not math.isfinite(temperature)
        or temperature <= 0
    ):
        raise ValueError("Temperature must be a positive finite number.")
    if (
        not isinstance(alpha, (int, float))
        or isinstance(alpha, bool)
        or not math.isfinite(alpha)
        or not 0 < alpha <= 1
    ):
        raise ValueError("Smoothing alpha must be in (0, 1].")
    if configuration.get("sample_rate") != SAMPLE_RATE:
        raise ValueError("Anti-spoofing audio must use a 16 kHz target rate.")
    for key in ("window_seconds", "hop_seconds"):
        if (
            not isinstance(configuration.get(key), (int, float))
            or isinstance(configuration[key], bool)
            or not math.isfinite(configuration[key])
            or configuration[key] <= 0
        ):
            raise ValueError(f"{key} must be a positive duration.")
    if configuration["hop_seconds"] > configuration["window_seconds"]:
        raise ValueError("Window hop cannot exceed the window duration.")
    timeout = configuration.get("inference_timeout_seconds")
    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("Inference timeout must be a positive finite number.")
    class_index = configuration.get("spoof_class_index")
    if not isinstance(class_index, int) or isinstance(class_index, bool) or class_index < 0:
        raise ValueError("Spoof class index must be a non-negative integer.")
    return configuration


def resample_mono(audio: Any, source_rate: int) -> np.ndarray:
    """Convert frame-major audio to mono float32 at 16 kHz."""
    if not isinstance(source_rate, int) or isinstance(source_rate, bool) or source_rate <= 0:
        raise ValueError("Source sample rate must be a positive integer.")
    waveform = np.asarray(audio)
    if waveform.dtype.kind in "iu":
        bounds = np.iinfo(waveform.dtype)
        if waveform.dtype.kind == "u":
            midpoint = (bounds.max + 1) / 2.0
            waveform = (waveform.astype(np.float32) - midpoint) / midpoint
        else:
            scale = max(abs(bounds.min), bounds.max)
            waveform = waveform.astype(np.float32) / float(scale)
    if waveform.ndim == 2:
        if waveform.shape[1] == 0:
            raise ValueError("Audio has no channels.")
        waveform = waveform.astype(np.float32).mean(axis=1)
    elif waveform.ndim != 1:
        raise ValueError("Audio must be a mono vector or frame-major channel matrix.")
    if waveform.size == 0:
        raise ValueError("Audio is empty.")
    waveform = waveform.astype(np.float32)
    if not np.all(np.isfinite(waveform)):
        raise ValueError("Audio contains non-finite samples.")
    if source_rate != SAMPLE_RATE:
        divisor = math.gcd(source_rate, SAMPLE_RATE)
        waveform = resample_poly(
            waveform,
            SAMPLE_RATE // divisor,
            source_rate // divisor,
        ).astype(np.float32)
    return np.clip(waveform, -1.0, 1.0)


def slice_windows(
    waveform: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    window_seconds: float = 4,
    hop_seconds: float = 2,
) -> list[np.ndarray]:
    """Slice full windows and pad a short clip or final hop-sized tail."""
    values = np.asarray(waveform, dtype=np.float32)
    if values.ndim != 1:
        raise ValueError("Window slicing expects mono audio.")
    if sample_rate <= 0 or window_seconds <= 0 or hop_seconds <= 0:
        raise ValueError("Sample rate and window durations must be positive.")
    if hop_seconds > window_seconds:
        raise ValueError("Window hop cannot exceed the window duration.")
    if values.size == 0:
        return []

    window_size = int(round(sample_rate * window_seconds))
    hop_size = int(round(sample_rate * hop_seconds))
    if values.size <= window_size:
        return [np.pad(values, (0, window_size - values.size))]

    windows = []
    for start in range(0, values.size, hop_size):
        section = values[start : start + window_size]
        if section.size == window_size:
            windows.append(section.copy())
        elif section.size >= hop_size:
            windows.append(np.pad(section, (0, window_size - section.size)))
            break
        else:
            break
    return windows


def _spoof_probability(logits: Any, temperature: float, spoof_class_index: int) -> float:
    values = np.asarray(logits, dtype=np.float64).reshape(-1)
    if values.size == 0 or not np.all(np.isfinite(values)):
        raise ValueError("Model logits must be a non-empty finite vector.")
    scaled = values / temperature
    if values.size == 1:
        value = float(scaled[0])
        probability = (
            1.0 / (1.0 + math.exp(-value))
            if value >= 0
            else math.exp(value) / (1.0 + math.exp(value))
        )
    else:
        if not 0 <= spoof_class_index < values.size:
            raise ValueError("Configured spoof class is outside model output.")
        shifted = scaled - np.max(scaled)
        probabilities = np.exp(shifted)
        probabilities /= probabilities.sum()
        probability = float(probabilities[spoof_class_index])
    return min(1.0 - 1e-6, max(1e-6, probability))


def _smooth(probabilities: list[float], alpha: float) -> float:
    if not probabilities:
        raise ValueError("Cannot smooth an empty probability series.")
    value = probabilities[0]
    for probability in probabilities[1:]:
        value = alpha * probability + (1.0 - alpha) * value
    return value


def _unavailable(error: str, partial: list[float] | None = None) -> AntiSpoofResult:
    return AntiSpoofResult(
        available=False,
        spoof_probabilities=partial or [],
        aggregate_probability=None,
        phi=0.0,
        reason="synthetic voice likelihood: unavailable (not estimated; no certainty implied)",
        error=error,
    )


class AntiSpoofAnalyzer:
    def __init__(
        self,
        model_path: str | None = None,
        *,
        model: AntiSpoofModel | None = None,
        configuration: dict[str, Any] | None = None,
    ):
        self.configuration = configuration or _load_config()
        self.model = model
        self.model_error = None
        if self.model is None:
            path = model_path or os.environ.get("MODEL_PATH")
            if not path:
                self.model_error = "MODEL_PATH is not configured."
            elif not Path(path).is_file():
                self.model_error = "Anti-spoofing ONNX model file is missing."
            else:
                try:
                    self.model = OnnxAntiSpoofModel(
                        path,
                        self.configuration.get("input_name"),
                    )
                except Exception as error:
                    logger.exception("Could not load anti-spoofing ONNX model.")
                    self.model_error = str(error)

    def analyze(self, audio: Any, sample_rate: int) -> AntiSpoofResult:
        if self.model is None:
            return _unavailable(self.model_error or "Anti-spoofing model is unavailable.")
        try:
            waveform = resample_mono(audio, sample_rate)
            configuration = self.configuration
            windows = slice_windows(
                waveform,
                window_seconds=float(configuration["window_seconds"]),
                hop_seconds=float(configuration["hop_seconds"]),
            )
            if not windows:
                return _unavailable("Audio did not contain a complete analysis window.")

            probabilities = []
            temperature = float(configuration["temperature"])
            spoof_class_index = int(configuration["spoof_class_index"])
            timeout_seconds = float(configuration["inference_timeout_seconds"])
            record_extractor_run("antispoof")
            with safe_span("voice.antispoof.inference"):
                for window in windows:
                    started = time.monotonic()
                    if isinstance(self.model, OnnxAntiSpoofModel):
                        logits = self.model.predict_logits(
                            window,
                            timeout_seconds=timeout_seconds,
                        )
                    else:
                        logits = self.model.predict_logits(window)
                    if time.monotonic() - started > timeout_seconds:
                        record_extractor_timeout("antispoof")
                        return _unavailable("Anti-spoofing inference timed out.")
                    probabilities.append(
                        _spoof_probability(logits, temperature, spoof_class_index)
                    )

            aggregate = _smooth(
                probabilities,
                float(configuration["smoothing_alpha"]),
            )
            phi = 1.0 - 2.0 * aggregate
            displayed_probability = min(0.999, max(0.001, aggregate))
            reason = (
                f"synthetic voice likelihood: {displayed_probability * 100:.1f}% "
                "(model estimate; not a certainty)"
            )
            return AntiSpoofResult(
                available=True,
                spoof_probabilities=probabilities,
                aggregate_probability=aggregate,
                phi=phi,
                reason=reason,
            )
        except TimeoutError:
            record_extractor_timeout("antispoof")
            return _unavailable("Anti-spoofing inference timed out.")
        except Exception as error:
            logger.exception("Anti-spoofing analysis failed.")
            return _unavailable(str(error))


def _decode_stream_value(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def process_stream_entry(
    redis_client: Any,
    analyzer: AntiSpoofAnalyzer,
    message_id: Any,
    fields: dict[Any, Any],
    *,
    result_stream: str,
) -> dict[str, Any]:
    decoded_fields = {
        _decode_stream_value(key): _decode_stream_value(value)
        for key, value in fields.items()
    }
    signal_id = decoded_fields.get("signal_id", "")
    try:
        audio_bytes = base64.b64decode(
            decoded_fields["audio_wav_b64"],
            validate=True,
        )
        audio, sample_rate = sf.read(
            BytesIO(audio_bytes),
            dtype="float32",
            always_2d=True,
        )
        with safe_span("voice.antispoof.process"):
            result = analyzer.analyze(audio, int(sample_rate))
    except Exception as error:
        logger.exception("Could not decode audio stream entry %s.", message_id)
        result = _unavailable(str(error))

    payload = {
        "signal_id": signal_id,
        "model_version": os.environ.get("ANTISPOOF_MODEL_VERSION", "unversioned"),
        **asdict(result),
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
    redis_client.xadd(
        result_stream,
        {
            "signal_id": signal_id,
            "result": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
    )
    return payload


def run_consumer(
    redis_client: Any,
    analyzer: AntiSpoofAnalyzer,
    *,
    input_stream: str = "voice.audio",
    result_stream: str = "voice.antispoof.results",
    consumer_group: str = "voice-antispoof",
    consumer_name: str = "voice-worker",
    block_ms: int = 1000,
) -> None:
    from redis.exceptions import ResponseError

    try:
        redis_client.xgroup_create(input_stream, consumer_group, id="0", mkstream=True)
    except ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise

    batches = redis_client.xreadgroup(
        consumer_group,
        consumer_name,
        {input_stream: "0"},
        count=8,
    )
    while True:
        if not batches:
            batches = redis_client.xreadgroup(
                consumer_group,
                consumer_name,
                {input_stream: ">"},
                count=8,
                block=block_ms,
            )
        for _, messages in batches:
            for message_id, fields in messages:
                payload = process_stream_entry(
                    redis_client,
                    analyzer,
                    message_id,
                    fields,
                    result_stream=result_stream,
                )
                redis_client.xack(input_stream, consumer_group, message_id)
                update_queue_depth(redis_client, input_stream)
                logger.info(
                    "Processed voice anti-spoof result for signal %s (available=%s).",
                    payload["signal_id"],
                    payload["available"],
                )
        batches = []
