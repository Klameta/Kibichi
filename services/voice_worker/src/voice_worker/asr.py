from __future__ import annotations

from collections.abc import Iterable, Mapping
import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Protocol
import unicodedata

import numpy as np
import soundfile as sf
import sqlalchemy as sa
import yaml

from kibichi_observability import (
    record_extractor_run,
    record_extractor_timeout,
    safe_span,
    update_queue_depth,
)

from .antispoof import SAMPLE_RATE, resample_mono
from .realtime import SQLTranscriptStore, publish_realtime_event

logger = logging.getLogger(__name__)
CONFIG_DIRECTORY = next(
    (
        parent / "config"
        for parent in Path(__file__).resolve().parents
        if (parent / "voice_asr.yaml").is_file()
    ),
    Path.cwd() / "config",
)
ASR_CONFIG_PATH = CONFIG_DIRECTORY / "voice_asr.yaml"
LIFETHREAT_CONFIG_PATH = CONFIG_DIRECTORY / "lifethreat.yaml"


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None


@dataclass(frozen=True)
class Coherence:
    phi: float
    speech_rate_wpm: float
    pause_ratio: float
    repetition_ratio: float
    indicators: tuple[str, ...]
    reasons: tuple[str, ...]


class Transcriber(Protocol):
    def transcribe(self, waveform: np.ndarray) -> Transcript: ...


class VoiceActivityDetector(Protocol):
    def speech_seconds(self, waveform: np.ndarray, sample_rate: int) -> float: ...


def load_asr_config() -> dict[str, Any]:
    configuration = yaml.safe_load(ASR_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(configuration, dict):
        raise ValueError("Voice ASR configuration must be a YAML mapping.")
    if configuration.get("sample_rate") != SAMPLE_RATE:
        raise ValueError("Voice ASR must use a 16 kHz sample rate.")
    if configuration.get("chunk_seconds") != 2:
        raise ValueError("Voice ASR must process two-second chunks.")
    if configuration.get("device") != "cpu" or configuration.get("compute_type") != "int8":
        raise ValueError("Voice ASR must use CPU int8 inference.")
    for key in ("vad_threshold", "inference_timeout_seconds", "near_verbatim_threshold"):
        value = configuration.get(key)
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"{key} must be a positive finite number.")
    if configuration["vad_threshold"] > 1 or configuration["near_verbatim_threshold"] > 1:
        raise ValueError("VAD threshold and transcript similarity must not exceed one.")
    for key in ("history_limit", "history_ttl_seconds", "cpu_threads"):
        value = configuration.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{key} must be a positive integer.")
    return configuration


class FasterWhisperTranscriber:
    def __init__(
        self,
        model_path: str | None = None,
        *,
        cpu_threads: int = 2,
        model: Any | None = None,
    ):
        if model is None:
            from faster_whisper import WhisperModel

            model = WhisperModel(
                model_path or os.environ.get("ASR_MODEL_PATH", "small"),
                device="cpu",
                compute_type="int8",
                cpu_threads=cpu_threads,
                num_workers=1,
            )
        self.model = model

    def transcribe(self, waveform: np.ndarray) -> Transcript:
        segments, info = self.model.transcribe(
            waveform,
            language=None,
            task="transcribe",
            beam_size=1,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        text = " ".join(
            segment.text.strip()
            for segment in segments
            if getattr(segment, "text", "").strip()
        ).strip()
        language = getattr(info, "language", None)
        return Transcript(text=text, language=language)


class SileroVoiceActivityDetector:
    def __init__(
        self,
        *,
        model: Any | None = None,
        torch_module: Any | None = None,
        threshold: float = 0.5,
    ):
        if model is None or torch_module is None:
            import torch
            from silero_vad import load_silero_vad

            torch_module = torch
            model = load_silero_vad(onnx=False)
            model.to("cpu")
        self.model = model
        self.torch = torch_module
        self.threshold = threshold

    def speech_seconds(self, waveform: np.ndarray, sample_rate: int) -> float:
        if sample_rate != SAMPLE_RATE:
            raise ValueError("Silero VAD input must be resampled to 16 kHz.")
        from silero_vad import get_speech_timestamps

        audio = self.torch.from_numpy(np.asarray(waveform, dtype=np.float32))
        timestamps = get_speech_timestamps(
            audio,
            self.model,
            sampling_rate=sample_rate,
            threshold=self.threshold,
        )
        samples = sum(
            max(0, int(span["end"]) - int(span["start"]))
            for span in timestamps
        )
        return min(len(waveform) / sample_rate, samples / sample_rate)


class LifeThreatMatcher:
    def __init__(self, phrases: Iterable[str], priority: str = "top"):
        normalized = {
            _normalize_text(phrase)
            for phrase in phrases
            if isinstance(phrase, str) and _normalize_text(phrase)
        }
        if not normalized:
            raise ValueError("Life-threat matcher requires at least one phrase.")
        self.phrases = tuple(sorted(normalized, key=len, reverse=True))
        self.priority = priority

    @classmethod
    def from_yaml(cls, path: str | Path = LIFETHREAT_CONFIG_PATH):
        configuration = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if not isinstance(configuration, dict):
            raise ValueError("Life-threat configuration must be a YAML mapping.")
        if configuration.get("priority") != "top":
            raise ValueError("Life-threat priority must remain top.")
        return cls(configuration.get("phrases", []), configuration["priority"])

    def matches(self, text: str) -> bool:
        normalized = _normalize_text(text)
        return any(
            re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", normalized)
            for phrase in self.phrases
        )


def _normalize_text(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^\w]+", " ", folded, flags=re.UNICODE).strip()


class PlaceGazetteer:
    def __init__(self, entries: Iterable[tuple[str, str]] = ()):
        names: dict[str, dict[str, set[str]]] = {}
        for cell, name in entries:
            normalized = _normalize_text(name)
            if len(normalized) >= 3:
                names.setdefault(normalized, {}).setdefault(name.strip(), set()).add(cell)
        self._names = names

    @classmethod
    def from_database_url(cls, database_url: str):
        engine = sa.create_engine(database_url, pool_pre_ping=True)
        try:
            with engine.connect() as connection:
                rows = connection.execute(
                    sa.text("SELECT h3_index, osm_names FROM place_profiles")
                )
                entries = []
                for cell, names in rows:
                    if isinstance(names, str):
                        names = json.loads(names)
                    if isinstance(names, list):
                        entries.extend(
                            (str(cell), name)
                            for name in names
                            if isinstance(name, str)
                        )
            return cls(entries)
        finally:
            engine.dispose()

    @classmethod
    def from_profiles(cls, profiles: Iterable[Mapping[str, Any]]):
        return cls(
            (str(profile["h3_index"]), name)
            for profile in profiles
            for name in profile.get("osm_names", [])
            if isinstance(name, str)
        )

    def extract(self, text: str) -> list[dict[str, Any]]:
        normalized = _normalize_text(text)
        matches = []
        for normalized_name in sorted(self._names, key=len, reverse=True):
            if re.search(rf"(?<!\w){re.escape(normalized_name)}(?!\w)", normalized):
                original_name = min(self._names[normalized_name])
                matches.append(
                    {
                        "name": original_name,
                        "h3_cells": sorted(self._names[normalized_name][original_name]),
                    }
                )
        return matches


_ADDRESS_PATTERNS = (
    re.compile(
        r"\b(?:улица|ул\.?|булевард|бул\.?|площад|пл\.?|street|st\.?|road|rd\.?|"
        r"avenue|ave\.?|boulevard|blvd\.?|lane|ln\.?)\s+"
        r"[^\W\d_][\wА-Яа-яЁё.'’\-]*"
        r"(?:\s+(?!(?:and|и)\b)[^\W\d_][\wА-Яа-яЁё.'’\-]*){0,3}"
        r"(?:\s*(?:№|#)?\s*\d+[А-Яа-яA-Za-z]?)?",
        re.IGNORECASE | re.UNICODE,
    ),
    re.compile(
        r"\b[\wА-Яа-яЁё.'’\-]+(?:\s+[\wА-Яа-яЁё.'’\-]+){0,2}\s+"
        r"(?:street|st\.?|road|rd\.?|avenue|ave\.?|boulevard|blvd\.?|lane|ln\.?)"
        r"\s*(?:№|#)?\s*\d+[A-Za-z]?\b",
        re.IGNORECASE | re.UNICODE,
    ),
    re.compile(
        r"\b\d+[A-Za-z]?\s+[\wА-Яа-яЁё.'’\-]+"
        r"(?:\s+[\wА-Яа-яЁё.'’\-]+){0,2}\s+"
        r"(?:street|st\.?|road|rd\.?|avenue|ave\.?|boulevard|blvd\.?|lane|ln\.?)\b",
        re.IGNORECASE | re.UNICODE,
    ),
)


def extract_addresses(text: str) -> list[str]:
    candidates = []
    for pattern in _ADDRESS_PATTERNS:
        for match in pattern.finditer(text):
            for candidate in re.split(
                r"\s+(?:and|и)\s+",
                match.group(0),
                flags=re.IGNORECASE,
            ):
                candidate = candidate.strip(" ,.;")
                if any(
                    address_pattern.fullmatch(candidate)
                    for address_pattern in _ADDRESS_PATTERNS
                ):
                    candidates.append(candidate)
    return list(dict.fromkeys(candidates))


def _repetition_ratio(text: str) -> float:
    words = re.findall(r"\b[\w'-]+\b", _normalize_text(text), flags=re.UNICODE)
    if not words:
        return 0.0
    return (len(words) - len(set(words))) / len(words)


def _has_disfluencies(text: str) -> bool:
    words = re.findall(r"\b[\w'-]+\b", _normalize_text(text), flags=re.UNICODE)
    if any(word in {"um", "uh", "erm", "ами", "ъ", "ъъ"} for word in words):
        return True
    return any(left == right for left, right in zip(words, words[1:]))


def analyze_coherence(
    text: str,
    *,
    chunk_seconds: float,
    speech_seconds: float,
    tts_like_prosody: bool = False,
    near_verbatim_across_calls: bool = False,
) -> Coherence:
    if (
        not math.isfinite(chunk_seconds)
        or not math.isfinite(speech_seconds)
        or chunk_seconds <= 0
        or speech_seconds < 0
    ):
        raise ValueError("Speech and chunk durations must be finite and valid.")
    speech_duration = min(speech_seconds, chunk_seconds)
    words = re.findall(r"\b[\w'-]+\b", text, flags=re.UNICODE)
    speech_rate = 60.0 * len(words) / speech_duration if speech_duration else 0.0
    pause_ratio = 1.0 - speech_duration / chunk_seconds
    repetition_ratio = _repetition_ratio(text)
    indicators = tuple(
        name
        for name, enabled in (
            ("tts_like_prosody", tts_like_prosody),
            ("near_verbatim_across_calls", near_verbatim_across_calls),
        )
        if enabled
    )
    has_disfluencies = _has_disfluencies(text)
    phi = -0.5 if len(indicators) >= 2 and not has_disfluencies else 0.0
    reasons = [
        "Speech rate, pauses, and repetition are descriptive only and do not count as negative evidence."
    ]
    if has_disfluencies:
        reasons.append("Detected disfluencies are neutral and suppress script-like evidence.")
    if phi < 0:
        reasons.append(
            "Script-like evidence is present because two independent indicators agree."
        )
    return Coherence(
        phi=phi,
        speech_rate_wpm=speech_rate,
        pause_ratio=pause_ratio,
        repetition_ratio=repetition_ratio,
        indicators=indicators,
        reasons=tuple(reasons),
    )


class RedisTranscriptHistory:
    def __init__(
        self,
        redis_client: Any,
        *,
        key: str = "voice:asr:recent-transcripts",
        limit: int = 100,
        ttl_seconds: int = 604800,
        similarity_threshold: float = 0.92,
    ):
        self.redis = redis_client
        self.key = key
        self.limit = limit
        self.ttl_seconds = ttl_seconds
        self.similarity_threshold = similarity_threshold

    def record(self, signal_id: str, text: str) -> bool:
        normalized = _normalize_text(text)
        if len(normalized) < 30:
            return False
        similar = False
        for raw in self.redis.lrange(self.key, 0, -1):
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            try:
                previous = json.loads(raw)
            except (TypeError, ValueError):
                continue
            previous_text = previous.get("text", "")
            if previous.get("signal_id") == signal_id or not previous_text:
                continue
            if SequenceMatcher(None, normalized, previous_text).ratio() >= self.similarity_threshold:
                similar = True
                break
        self.redis.rpush(
            self.key,
            json.dumps(
                {"signal_id": signal_id, "text": normalized},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        )
        self.redis.ltrim(self.key, -self.limit, -1)
        self.redis.expire(self.key, self.ttl_seconds)
        return similar


class StreamingAsr:
    def __init__(
        self,
        *,
        transcriber: Transcriber | None,
        vad: VoiceActivityDetector | None,
        life_threat_matcher: LifeThreatMatcher,
        redis_client: Any,
        gazetteer: PlaceGazetteer | None = None,
        history: RedisTranscriptHistory | None = None,
        transcript_store: SQLTranscriptStore | None = None,
        gazetteer_available: bool | None = None,
        chunk_seconds: int = 2,
        inference_timeout_seconds: float = 30,
        component_error: str | None = None,
    ):
        if (
            chunk_seconds != 2
            or not math.isfinite(inference_timeout_seconds)
            or inference_timeout_seconds <= 0
        ):
            raise ValueError(
                "Streaming ASR chunks must be two seconds and inference timeout positive."
            )
        self.transcriber = transcriber
        self.vad = vad
        self.life_threat_matcher = life_threat_matcher
        self.redis = redis_client
        self.gazetteer = gazetteer or PlaceGazetteer()
        self.gazetteer_available = (
            gazetteer is not None
            if gazetteer_available is None
            else gazetteer_available
        )
        self.history = history
        self.transcript_store = transcript_store
        self.chunk_seconds = chunk_seconds
        self.inference_timeout_seconds = inference_timeout_seconds
        self.component_error = component_error
        self._buffers: dict[str, np.ndarray] = {}
        self._transcripts: dict[str, list[str]] = {}
        self._overrides: set[str] = set()

    def process_audio(
        self,
        signal_id: str,
        audio: Any,
        sample_rate: int,
        *,
        final: bool = False,
        tts_like_prosody: bool = False,
    ) -> list[dict[str, Any]]:
        waveform = resample_mono(audio, sample_rate)
        buffered = self._buffers.get(signal_id, np.empty(0, dtype=np.float32))
        buffered = np.concatenate((buffered, waveform))
        chunk_samples = SAMPLE_RATE * self.chunk_seconds
        outputs = []
        while buffered.size >= chunk_samples:
            chunk, buffered = buffered[:chunk_samples], buffered[chunk_samples:]
            outputs.append(self._process_chunk(signal_id, chunk, tts_like_prosody))
        if final and buffered.size:
            if buffered.size >= SAMPLE_RATE // 4:
                chunk = np.pad(buffered, (0, chunk_samples - buffered.size))
                outputs.append(self._process_chunk(signal_id, chunk, tts_like_prosody))
            buffered = np.empty(0, dtype=np.float32)
        if final:
            self._buffers.pop(signal_id, None)
            self._transcripts.pop(signal_id, None)
            self._overrides.discard(signal_id)
        else:
            self._buffers[signal_id] = buffered
        return [output for output in outputs if output is not None]

    def _process_chunk(
        self,
        signal_id: str,
        waveform: np.ndarray,
        tts_like_prosody: bool,
    ) -> dict[str, Any] | None:
        if self.component_error or self.transcriber is None or self.vad is None:
            return self._publish_unavailable(
                signal_id,
                self.component_error or "ASR or VAD model is unavailable.",
            )
        try:
            speech_seconds = self.vad.speech_seconds(waveform, SAMPLE_RATE)
            if speech_seconds <= 0:
                return None
            started = time.monotonic()
            record_extractor_run("asr")
            with safe_span("voice.asr.inference"):
                transcript = self.transcriber.transcribe(waveform)
            if not isinstance(transcript, Transcript):
                transcript = Transcript(
                    text=str(getattr(transcript, "text", "")),
                    language=getattr(transcript, "language", None),
                )
            text = transcript.text.strip()
            if not text:
                return None
            if time.monotonic() - started > self.inference_timeout_seconds:
                record_extractor_timeout("asr")
                return self._publish_unavailable(signal_id, "ASR inference timed out.")

            partials = self._transcripts.setdefault(signal_id, [])
            partials.append(text)
            cumulative = " ".join(partials)
            life_threat = self.life_threat_matcher.matches(cumulative)
            if life_threat:
                self._overrides.add(signal_id)
            near_verbatim = (
                self.history.record(signal_id, cumulative)
                if self.history is not None
                else False
            )
            coherence = analyze_coherence(
                text,
                chunk_seconds=float(self.chunk_seconds),
                speech_seconds=speech_seconds,
                tts_like_prosody=tts_like_prosody,
                near_verbatim_across_calls=near_verbatim,
            )
            payload = {
                "signal_id": signal_id,
                "available": True,
                "partial": True,
                "text": text,
                "transcript": cumulative,
                "language": transcript.language,
                "life_threat_override": signal_id in self._overrides,
                "priority": self.life_threat_matcher.priority
                if signal_id in self._overrides
                else None,
                "place_names": self.gazetteer.extract(cumulative),
                "place_gazetteer_available": self.gazetteer_available,
                "addresses": extract_addresses(cumulative),
                "coherence": asdict(coherence),
                "processed_at": datetime.now(timezone.utc).isoformat(),
            }
            self._publish_transcript(signal_id, payload)
            return payload
        except TimeoutError:
            record_extractor_timeout("asr")
            return self._publish_unavailable(signal_id, "ASR inference timed out.")
        except Exception as error:
            logger.exception("Streaming ASR failed for signal %s.", signal_id)
            return self._publish_unavailable(signal_id, str(error))

    def _publish_unavailable(self, signal_id: str, error: str) -> dict[str, Any]:
        payload = {
            "signal_id": signal_id,
            "available": False,
            "partial": True,
            "text": "",
            "transcript": " ".join(self._transcripts.get(signal_id, [])),
            "language": None,
            "life_threat_override": signal_id in self._overrides,
            "priority": self.life_threat_matcher.priority
            if signal_id in self._overrides
            else None,
            "place_names": [],
            "place_gazetteer_available": self.gazetteer_available,
            "addresses": [],
            "coherence": {
                "phi": 0.0,
                "speech_rate_wpm": 0.0,
                "pause_ratio": 0.0,
                "repetition_ratio": 0.0,
                "indicators": [],
                "reasons": ["Unavailable ASR/VAD output is neutral."],
            },
            "error": error,
            "processed_at": datetime.now(timezone.utc).isoformat(),
        }
        self._publish_transcript(signal_id, payload)
        return payload

    def _publish_transcript(self, signal_id: str, payload: dict[str, Any]) -> None:
        event = {"event": "transcript.partial", **payload}
        published_event = publish_realtime_event(
            self.redis,
            f"transcript:{signal_id}",
            event,
        )
        if self.transcript_store is not None:
            try:
                self.transcript_store.append(published_event)
            except sa.exc.SQLAlchemyError:
                logger.exception("Could not persist transcript for signal %s.", signal_id)


def build_streaming_asr(
    redis_client: Any,
    *,
    configuration: Mapping[str, Any] | None = None,
    database_url: str | None = None,
) -> StreamingAsr:
    configuration = dict(configuration or load_asr_config())
    matcher = LifeThreatMatcher.from_yaml()
    component_error = None
    transcriber = None
    vad = None
    try:
        transcriber = FasterWhisperTranscriber(
            os.environ.get("ASR_MODEL_PATH", str(configuration["model"])),
            cpu_threads=int(configuration["cpu_threads"]),
        )
        vad = SileroVoiceActivityDetector(
            threshold=float(configuration["vad_threshold"]),
        )
    except Exception as error:
        logger.exception("Could not load ASR/VAD models.")
        component_error = str(error)

    gazetteer = PlaceGazetteer()
    gazetteer_available = False
    active_database_url = database_url or os.environ.get("DATABASE_URL")
    transcript_store = None
    if active_database_url:
        try:
            transcript_store = SQLTranscriptStore(
                sa.create_engine(active_database_url, pool_pre_ping=True)
            )
        except sa.exc.SQLAlchemyError:
            logger.exception("Could not create persistent transcript storage.")
        try:
            gazetteer = PlaceGazetteer.from_database_url(active_database_url)
            gazetteer_available = True
        except Exception:
            logger.exception("Could not load the OSM place-name gazetteer.")

    history = RedisTranscriptHistory(
        redis_client,
        limit=int(configuration["history_limit"]),
        ttl_seconds=int(configuration["history_ttl_seconds"]),
        similarity_threshold=float(configuration["near_verbatim_threshold"]),
    )
    return StreamingAsr(
        transcriber=transcriber,
        vad=vad,
        life_threat_matcher=matcher,
        redis_client=redis_client,
        gazetteer=gazetteer,
        gazetteer_available=gazetteer_available,
        history=history,
        transcript_store=transcript_store,
        chunk_seconds=int(configuration["chunk_seconds"]),
        inference_timeout_seconds=float(
            configuration["inference_timeout_seconds"]
        ),
        component_error=component_error,
    )


def _decode(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def process_stream_entry(
    redis_client: Any,
    service: StreamingAsr,
    message_id: Any,
    fields: Mapping[Any, Any],
) -> list[dict[str, Any]]:
    decoded = {_decode(key): _decode(value) for key, value in fields.items()}
    signal_id = decoded.get("signal_id", "")
    try:
        audio_bytes = base64.b64decode(
            decoded["audio_wav_b64"],
            validate=True,
        )
        audio, sample_rate = sf.read(
            BytesIO(audio_bytes),
            dtype="float32",
            always_2d=True,
        )
        return service.process_audio(
            signal_id,
            audio,
            int(sample_rate),
            final=decoded.get("final", "").casefold() in {"1", "true", "yes"},
            tts_like_prosody=decoded.get("tts_like_prosody", "").casefold()
            in {"1", "true", "yes"},
        )
    except Exception as error:
        logger.exception("Could not decode ASR audio stream entry %s.", message_id)
        return [service._publish_unavailable(signal_id, str(error))]


def run_asr_consumer(
    redis_client: Any,
    service: StreamingAsr,
    *,
    input_stream: str = "voice.audio",
    consumer_group: str = "voice-asr",
    consumer_name: str = "voice-worker-asr",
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
                outputs = process_stream_entry(
                    redis_client,
                    service,
                    message_id,
                    fields,
                )
                redis_client.xack(input_stream, consumer_group, message_id)
                update_queue_depth(redis_client, input_stream)
                logger.info(
                    "Processed %s ASR partial(s) for signal %s.",
                    len(outputs),
                    outputs[0]["signal_id"] if outputs else "unknown",
                )
        batches = []
