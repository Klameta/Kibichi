from datetime import datetime, timezone
import json
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


EVENT_STREAM = "realtime:events"
MAX_EVENT_HISTORY = 10_000
transcript_metadata = sa.MetaData()
json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
transcripts = sa.Table(
    "transcripts",
    transcript_metadata,
    sa.Column("transcript_event_id", sa.String(36), primary_key=True),
    sa.Column("signal_id", sa.String(36), nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("transcript", sa.Text, nullable=False),
    sa.Column("language", sa.String(16)),
    sa.Column("available", sa.Boolean, nullable=False),
    sa.Column("life_threat_override", sa.Boolean, nullable=False),
    sa.Column("payload", json_type, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)


class SQLTranscriptStore:
    def __init__(self, engine):
        self.engine = engine

    def append(self, event):
        timestamp = event.get("processed_at")
        created_at = (
            datetime.fromisoformat(timestamp)
            if isinstance(timestamp, str)
            else datetime.now(timezone.utc)
        )
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        else:
            created_at = created_at.astimezone(timezone.utc)
        with self.engine.begin() as connection:
            connection.execute(
                sa.insert(transcripts).values(
                    transcript_event_id=str(uuid.uuid4()),
                    signal_id=event["signal_id"],
                    text=event.get("text", ""),
                    transcript=event.get("transcript", ""),
                    language=event.get("language"),
                    available=bool(event.get("available")),
                    life_threat_override=bool(event.get("life_threat_override")),
                    payload=event,
                    created_at=created_at,
                )
            )


def publish_realtime_event(redis_client, channel, event):
    event_type = event.get("event") or event.get("type") or "transcript.partial"
    stored_event = dict(event)
    stored_event["event"] = event_type
    stored_event["type"] = event_type
    encoded = json.dumps(
        stored_event,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    cursor = redis_client.xadd(
        EVENT_STREAM,
        {"event": encoded},
        maxlen=MAX_EVENT_HISTORY,
        approximate=True,
    )
    cursor = cursor.decode("ascii") if isinstance(cursor, bytes) else str(cursor)
    stored_event["seq"] = cursor
    redis_client.publish(
        channel,
        json.dumps(
            stored_event,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
    return stored_event
