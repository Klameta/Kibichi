import base64
from io import BytesIO
import json
from types import SimpleNamespace

import fakeredis
import numpy as np
import soundfile as sf
import sqlalchemy as sa

from voice_worker.asr import (
    FasterWhisperTranscriber,
    LifeThreatMatcher,
    PlaceGazetteer,
    RedisTranscriptHistory,
    StreamingAsr,
    Transcript,
    analyze_coherence,
    extract_addresses,
    process_stream_entry,
)
from tools.synth.src.synth.audio import add_background_noise
from tools.synth.src.synth.generator import generate_dataset
from voice_worker.realtime import SQLTranscriptStore, transcript_metadata, transcripts


class FakeVad:
    def speech_seconds(self, waveform, sample_rate):
        return min(1.4, len(waveform) / sample_rate)


class FakeTranscriber:
    def __init__(self, texts, language="en"):
        self.texts = list(texts)
        self.language = language
        self.calls = 0

    def transcribe(self, waveform):
        text = self.texts[min(self.calls, len(self.texts) - 1)]
        self.calls += 1
        return Transcript(text, self.language)


def _service(redis_client, transcriber, *, gazetteer=None, history=None):
    return StreamingAsr(
        transcriber=transcriber,
        vad=FakeVad(),
        life_threat_matcher=LifeThreatMatcher.from_yaml(),
        redis_client=redis_client,
        gazetteer=gazetteer,
        history=history,
    )


def test_streaming_audio_is_buffered_into_two_second_partials_and_override_is_sticky():
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    pubsub = redis_client.pubsub()
    pubsub.subscribe("transcript:signal-1")
    pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
    transcriber = FakeTranscriber(["Someone cannot", "breathe"], language="en")
    service = _service(redis_client, transcriber)

    assert service.process_audio(
        "signal-1",
        np.ones(16000, dtype=np.float32),
        16000,
    ) == []
    outputs = service.process_audio(
        "signal-1",
        np.ones(3 * 16000, dtype=np.float32),
        16000,
    )

    assert len(outputs) == 2
    assert [item["language"] for item in outputs] == ["en", "en"]
    assert outputs[0]["life_threat_override"] is False
    assert outputs[1]["life_threat_override"] is True
    assert outputs[1]["priority"] == "top"
    published = [
        json.loads(pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)["data"])
        for _ in range(2)
    ]
    assert [message["text"] for message in published] == ["Someone cannot", "breathe"]
    stored = redis_client.xrange("realtime:events")
    assert len(stored) == 2
    assert all(
        json.loads(fields["event"])["event"] == "transcript.partial"
        for _, fields in stored
    )


def test_transcript_store_persists_each_published_partial(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'transcripts.sqlite3'}")
    transcript_metadata.create_all(engine)
    store = SQLTranscriptStore(engine)

    store.append(
        {
            "signal_id": "signal-1",
            "event": "transcript.partial",
            "type": "transcript.partial",
            "text": "Fire",
            "transcript": "There is a fire.",
            "language": "en",
            "available": True,
            "life_threat_override": False,
            "processed_at": "2026-11-28T12:00:02+00:00",
        }
    )

    with engine.connect() as connection:
        row = connection.execute(sa.select(transcripts)).mappings().one()
    assert row["signal_id"] == "signal-1"
    assert row["transcript"] == "There is a fire."
    assert row["payload"]["type"] == "transcript.partial"
    engine.dispose()


def test_life_threat_matcher_recognizes_bulgarian_and_english_phrases():
    matcher = LifeThreatMatcher.from_yaml()

    assert matcher.matches("The person can't breathe!")
    assert matcher.matches("Човекът е в безсъзнание.")
    assert not matcher.matches("The caller is breathing.")


def test_faster_whisper_adapter_requests_automatic_language_detection():
    class Model:
        def __init__(self):
            self.options = None

        def transcribe(self, waveform, **options):
            self.options = options
            return iter([SimpleNamespace(text=" Здравейте ")]), SimpleNamespace(language="bg")

    model = Model()
    result = FasterWhisperTranscriber(model=model).transcribe(np.zeros(32000, dtype=np.float32))

    assert result == Transcript("Здравейте", "bg")
    assert model.options["language"] is None
    assert model.options["task"] == "transcribe"
    assert model.options["vad_filter"] is False


def test_gazetteer_matches_osm_names_and_extracts_local_addresses():
    gazetteer = PlaceGazetteer.from_profiles(
        [
            {"h3_index": "891f1d4893fffff", "osm_names": ["Площад Славейков", "Clinic North"]},
        ]
    )

    found = gazetteer.extract("Meet us at Площад Славейков.")

    assert found == [
        {"name": "Площад Славейков", "h3_cells": ["891f1d4893fffff"]}
    ]
    assert extract_addresses("бул. Витоша 10 and 10 Main Street") == [
        "бул. Витоша 10",
        "10 Main Street",
    ]


def test_incoherence_and_repetition_are_neutral_unless_two_indicators_agree():
    hesitant = analyze_coherence(
        "Um, I I mean, wait, I am not sure",
        chunk_seconds=2,
        speech_seconds=0.8,
    )
    one_indicator = analyze_coherence(
        "A repeated scripted sentence that is long enough to compare across separate calls.",
        chunk_seconds=2,
        speech_seconds=1,
        near_verbatim_across_calls=True,
    )
    corroborated = analyze_coherence(
        "A repeated scripted sentence that is long enough to compare across separate calls.",
        chunk_seconds=2,
        speech_seconds=1,
        tts_like_prosody=True,
        near_verbatim_across_calls=True,
    )
    shocked = analyze_coherence(
        "Um, I I mean, wait, I am not sure",
        chunk_seconds=2,
        speech_seconds=0.8,
        tts_like_prosody=True,
        near_verbatim_across_calls=True,
    )

    assert hesitant.phi == 0
    assert hesitant.pause_ratio > 0
    assert hesitant.repetition_ratio > 0
    assert one_indicator.phi == 0
    assert corroborated.phi < 0
    assert len(corroborated.indicators) == 2
    assert shocked.phi == 0


def test_near_verbatim_history_compares_across_distinct_signals_only():
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    history = RedisTranscriptHistory(redis_client, similarity_threshold=0.9)
    phrase = "A sufficiently long synthetic report describing the same fictional event."

    assert history.record("call-a", phrase) is False
    assert history.record("call-a", phrase) is False
    assert history.record("call-b", phrase) is True


def test_vad_silence_skips_transcription_and_model_failure_is_neutral():
    class SilentVad:
        def speech_seconds(self, waveform, sample_rate):
            return 0

    class BrokenTranscriber:
        def transcribe(self, waveform):
            raise RuntimeError("model unavailable")

    redis_client = fakeredis.FakeRedis(decode_responses=True)
    silent_service = StreamingAsr(
        transcriber=FakeTranscriber(["unused"]),
        vad=SilentVad(),
        life_threat_matcher=LifeThreatMatcher.from_yaml(),
        redis_client=redis_client,
    )
    assert silent_service.process_audio(
        "silence",
        np.zeros(2 * 16000, dtype=np.float32),
        16000,
    ) == []

    broken_service = _service(redis_client, BrokenTranscriber())
    output = broken_service.process_audio(
        "broken",
        np.ones(2 * 16000, dtype=np.float32),
        16000,
    )[0]
    assert output["available"] is False
    assert output["coherence"]["phi"] == 0
    assert "model unavailable" in output["error"]


def test_asr_timeout_returns_unavailable_without_negative_evidence():
    import time

    class SlowTranscriber:
        def transcribe(self, waveform):
            time.sleep(0.01)
            return Transcript("A delayed partial transcript", "en")

    redis_client = fakeredis.FakeRedis(decode_responses=True)
    service = StreamingAsr(
        transcriber=SlowTranscriber(),
        vad=FakeVad(),
        life_threat_matcher=LifeThreatMatcher.from_yaml(),
        redis_client=redis_client,
        inference_timeout_seconds=0.001,
    )

    output = service.process_audio(
        "slow",
        np.ones(2 * 16000, dtype=np.float32),
        16000,
    )[0]

    assert output["available"] is False
    assert output["coherence"]["phi"] == 0
    assert "timed out" in output["error"]


def test_shocked_caller_synthetic_audio_never_gets_negative_coherence(tmp_path):
    dataset = generate_dataset(calls=36, reports=0, seed=42)
    shocked_calls = [
        call for call in dataset["calls"]
        if call["scenario"] == "genuine_shocked_caller"
    ]
    assert shocked_calls
    time_axis = np.arange(4 * 16000, dtype=np.float32) / 16000
    voice_sample = (0.25 * np.sin(2 * np.pi * 180 * time_axis)).astype(np.float32)
    source_path = tmp_path / "synthetic-voice.wav"
    sf.write(source_path, voice_sample, 16000)

    for call in shocked_calls:
        noisy_path = tmp_path / f"{call['call_id']}.wav"
        add_background_noise(
            source_path,
            noisy_path,
            seed=call["seed"],
            call_id=call["call_id"],
            interrupted=True,
        )
        audio, sample_rate = sf.read(noisy_path, dtype="float32")
        redis_client = fakeredis.FakeRedis(decode_responses=True)
        history = RedisTranscriptHistory(redis_client, similarity_threshold=0.9)
        history.record("prior-call", call["transcript"])
        service = StreamingAsr(
            transcriber=FakeTranscriber([call["transcript"]]),
            vad=FakeVad(),
            life_threat_matcher=LifeThreatMatcher.from_yaml(),
            redis_client=redis_client,
            history=history,
        )

        outputs = service.process_audio(
            call["call_id"],
            audio,
            sample_rate,
            final=True,
            tts_like_prosody=True,
        )

        assert outputs
        assert call["label"] == "GENUINE"
        assert all(item["coherence"]["phi"] == 0 for item in outputs)


def test_stream_entry_publishes_partial_transcript():
    audio_file = BytesIO()
    sf.write(audio_file, np.zeros(2 * 16000, dtype=np.float32), 16000, format="WAV")
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    pubsub = redis_client.pubsub()
    pubsub.subscribe("transcript:signal-stream")
    pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
    service = _service(redis_client, FakeTranscriber(["The caller reports severe bleeding"]))

    outputs = process_stream_entry(
        redis_client,
        service,
        "1-0",
        {
            "signal_id": "signal-stream",
            "audio_wav_b64": base64.b64encode(audio_file.getvalue()).decode("ascii"),
        },
    )

    assert len(outputs) == 1
    message = pubsub.get_message(ignore_subscribe_messages=True, timeout=1)
    assert json.loads(message["data"])["life_threat_override"] is True
