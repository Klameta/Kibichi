from array import array
from collections import Counter
import json
import wave

import sqlalchemy as sa

from synth.audio import add_background_noise
from synth.cli import build_parser, generate, main
from synth.generator import (
    REGISTRATION_LEVELS,
    SCENARIO_LABELS,
    generate_dataset,
)


def test_generation_is_deterministic_and_balanced():
    first = generate_dataset(calls=90, reports=90, seed=42)
    second = generate_dataset(calls=90, reports=90, seed=42)
    different_seed = generate_dataset(calls=90, reports=90, seed=43)

    assert first == second
    assert first != different_seed
    for collection in (first["calls"], first["app_reports"]):
        labels = Counter(record["label"] for record in collection)
        assert abs(labels["GENUINE"] - labels["NON_GENUINE"]) <= 1
        assert {record["scenario"] for record in collection} == set(SCENARIO_LABELS)


def test_ground_truth_covers_every_scenario_and_marks_shocked_callers_genuine():
    dataset = generate_dataset(calls=90, reports=90, seed=42)
    truth_by_item = {record["item_id"]: record for record in dataset["ground_truth"]}

    for scenario in SCENARIO_LABELS:
        calls = [call for call in dataset["calls"] if call["scenario"] == scenario]
        reports = [
            report for report in dataset["app_reports"]
            if report["scenario"] == scenario
        ]
        assert calls and reports
        assert all(truth_by_item[call["call_id"]]["scenario"] == scenario for call in calls)
        assert all(
            truth_by_item[report["report_id"]]["scenario"] == scenario
            for report in reports
        )

    shocked = [
        call for call in dataset["calls"]
        if call["scenario"] == "genuine_shocked_caller"
    ]
    assert all(call["label"] == "GENUINE" for call in shocked)
    assert all(
        truth_by_item[call["call_id"]]["synthetic_voice"] is True
        and truth_by_item[call["call_id"]]["features"]["real_person_cloned"] is False
        for call in shocked
    )
    assert set(dataset["cell_sites"][0]) >= {
        "azimuth_degrees",
        "beamwidth_degrees",
        "radius_m",
    }
    assert len(dataset["cell_sites"]) == 37
    assert {account["registration_level"] for account in dataset["accounts"]} == set(
        REGISTRATION_LEVELS
    )


def test_cli_writes_manifests_and_inserts_database_rows(tmp_path):
    args = build_parser().parse_args(
        [
            "generate",
            "--calls",
            "18",
            "--reports",
            "36",
            "--seed",
            "42",
            "--output",
            str(tmp_path),
            "--no-audio",
        ]
    )

    assert generate(args) == 0
    assert json.loads(
        (tmp_path / "metadata.json").read_text(encoding="utf-8")
    )["audio_rendered"] is False
    calls = [
        json.loads(line)
        for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(calls) == 18
    assert all(call["audio_path"] is None for call in calls)
    assert all(call["audio_rendered"] is False for call in calls)

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'dataset.sqlite3'}")
    try:
        with engine.connect() as connection:
            assert connection.scalar(sa.text("SELECT count(*) FROM synth_calls")) == 18
            assert connection.scalar(sa.text("SELECT count(*) FROM synth_app_reports")) == 36
            assert connection.scalar(sa.text("SELECT count(*) FROM synth_ground_truth")) == 54
    finally:
        engine.dispose()


def test_audio_noise_and_interruption_are_deterministic(tmp_path):
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes(array("h", [1000] * 4000).tobytes())

    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    for output in (first, second):
        add_background_noise(source, output, seed=42, call_id="call-000001", interrupted=True)

    assert first.read_bytes() == second.read_bytes()
    with wave.open(str(first), "rb") as wav:
        samples = array("h")
        samples.frombytes(wav.readframes(wav.getnframes()))
    assert samples[2000:2333] == array("h", [0] * 333)
    assert samples[0] != 1000


def test_cli_reads_repository_env_file(tmp_path, monkeypatch):
    output = tmp_path / "env-output"
    (tmp_path / ".env").write_text(
        f"SYNTH_OUTPUT_DIR={output}\nSYNTH_DATABASE_URL=\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SYNTH_OUTPUT_DIR", raising=False)
    monkeypatch.delenv("SYNTH_DATABASE_URL", raising=False)

    assert main(["generate", "--calls", "10", "--reports", "0", "--no-audio"]) == 0
    assert (output / "metadata.json").is_file()
