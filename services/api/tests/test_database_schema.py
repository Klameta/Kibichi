from datetime import datetime, timezone
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from kibichi_api.models import (
    accounts,
    call_transcripts,
    calls,
    devices,
    evidence,
    locations,
    metadata,
    operators,
    score_events,
    transcripts,
)


@pytest.fixture
def dispatch_engine(tmp_path):
    engine = sa.create_engine(
        URL.create("sqlite", database=str(tmp_path / "dispatch.sqlite3"))
    )

    @sa.event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_dispatch_schema_extends_existing_app_tables():
    assert calls.c.call_id.primary_key
    assert "dispatch_status" in calls.c
    assert "assigned_operator_id" in calls.c
    assert "scorer_type" in score_events.c
    assert transcripts.name == "transcripts"
    assert "transcript" in transcripts.c
    assert "call_transcripts" in metadata.tables
    assert "scores" not in metadata.tables
    assert "audit_events" not in metadata.tables


def test_dispatch_records_persist_against_existing_call_id(dispatch_engine):
    call_id = str(uuid.uuid4())
    operator_id = str(uuid.uuid4())
    evidence_id = str(uuid.uuid4())
    timestamp = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)

    with dispatch_engine.begin() as connection:
        connection.execute(
            sa.insert(accounts).values(
                account_id="dispatch-account",
                registration_level="verified",
            )
        )
        connection.execute(
            sa.insert(devices).values(
                device_id="dispatch-device",
                public_key=b"d" * 32,
                account_id="dispatch-account",
            )
        )
        connection.execute(
            sa.insert(operators).values(
                id=operator_id,
                username="dispatcher-1",
                display_name="Test Dispatcher",
                role="dispatcher",
            )
        )
        connection.execute(
            sa.insert(calls).values(
                call_id=call_id,
                device_id="dispatch-device",
                created_at=timestamp,
                updated_at=timestamp,
                received_at=timestamp,
                dispatch_status="assigned",
                incident_category="fire",
                priority="high",
                assigned_operator_id=operator_id,
            )
        )
        connection.execute(
            sa.insert(evidence).values(
                id=evidence_id,
                call_id=call_id,
                evidence_type="audio",
                storage_reference="calls/test/audio.webm",
                content_sha256="a" * 64,
                file_size_bytes=128,
            )
        )
        connection.execute(
            sa.insert(locations).values(
                id=str(uuid.uuid4()),
                call_id=call_id,
                location_source="gps",
                accuracy_meters=5.0,
            )
        )
        connection.execute(
            sa.insert(call_transcripts).values(
                id=str(uuid.uuid4()),
                call_id=call_id,
                evidence_id=evidence_id,
                transcript_text="Synthetic emergency report.",
                language_code="en",
                confidence=0.95,
            )
        )
        connection.execute(
            sa.insert(score_events).values(
                score_event_id=str(uuid.uuid4()),
                call_id=call_id,
                score=0.95,
                label="high",
                trigger="interval",
                scorer_type="ml",
                reasons=[],
                missing_groups=[],
                input_snapshot={"source": "test"},
            )
        )

        stored = connection.execute(
            sa.select(
                calls.c.dispatch_status,
                calls.c.assigned_operator_id,
                evidence.c.evidence_type,
                call_transcripts.c.transcript_text,
                score_events.c.scorer_type,
            )
            .select_from(
                calls.join(operators, calls.c.assigned_operator_id == operators.c.id)
                .join(evidence, evidence.c.call_id == calls.c.call_id)
                .join(call_transcripts, call_transcripts.c.evidence_id == evidence.c.id)
                .join(score_events, score_events.c.call_id == calls.c.call_id)
            )
            .where(calls.c.call_id == call_id)
        ).one()

    assert stored.dispatch_status == "assigned"
    assert stored.assigned_operator_id == operator_id
    assert stored.evidence_type == "audio"
    assert stored.transcript_text == "Synthetic emergency report."
    assert stored.scorer_type == "ml"


def test_dispatch_evidence_rejects_unknown_types(dispatch_engine):
    with dispatch_engine.begin() as connection:
        connection.execute(
            sa.insert(devices).values(
                device_id="dispatch-device",
                public_key=b"d" * 32,
            )
        )
        connection.execute(
            sa.insert(calls).values(
                call_id="dispatch-call",
                device_id="dispatch-device",
            )
        )

    with pytest.raises(IntegrityError):
        with dispatch_engine.begin() as connection:
            connection.execute(
                sa.insert(evidence).values(
                    id="dispatch-evidence",
                    call_id="dispatch-call",
                    evidence_type="unknown",
                    storage_reference="calls/test/unknown",
                )
            )
