from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from kibichi_api.models import audit_chain_state, audit_log

GENESIS_HASH = "0" * 64


class AuditChainError(RuntimeError):
    pass


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat(timespec="microseconds")


def _hashable_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sequence": int(row["sequence"]),
        "audit_id": str(row["audit_id"]),
        "signal_id": row["signal_id"],
        "actor": row["actor"],
        "action": row["action"],
        "created_at": _timestamp(row["created_at"]),
        "payload": row["payload"],
    }


def audit_payload_hash(row: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(_hashable_row(row))).hexdigest()


def _ensure_chain_state(connection: Connection) -> None:
    dialect = connection.dialect.name
    values = {"state_id": 1, "head_sequence": 0, "head_hash": GENESIS_HASH}
    if dialect == "postgresql":
        statement = (
            postgresql.insert(audit_chain_state)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[audit_chain_state.c.state_id])
        )
    elif dialect == "sqlite":
        statement = (
            sqlite.insert(audit_chain_state)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[audit_chain_state.c.state_id])
        )
    else:
        exists = connection.execute(
            sa.select(audit_chain_state.c.state_id).where(
                audit_chain_state.c.state_id == 1
            )
        ).first()
        if exists:
            return
        statement = sa.insert(audit_chain_state).values(**values)
    try:
        connection.execute(statement)
    except IntegrityError:
        if dialect not in {"postgresql", "sqlite"}:
            raise


def append_audit_record(
    connection: Connection,
    *,
    signal_id: str | None,
    actor: str,
    action: str,
    payload: dict[str, Any],
    created_at: datetime | None = None,
) -> dict[str, Any]:
    if not actor or len(actor) > 128:
        raise ValueError("Audit actor must contain 1–128 characters.")
    if not action or len(action) > 80:
        raise ValueError("Audit action must contain 1–80 characters.")
    if not isinstance(payload, dict):
        raise TypeError("Audit payload must be a JSON object.")

    _ensure_chain_state(connection)
    state = connection.execute(
        sa.select(
            audit_chain_state.c.head_sequence,
            audit_chain_state.c.head_hash,
        )
        .where(audit_chain_state.c.state_id == 1)
        .with_for_update()
    ).mappings().one()
    sequence = int(state["head_sequence"]) + 1
    timestamp = created_at or datetime.now(timezone.utc)
    record = {
        "sequence": sequence,
        "audit_id": str(uuid.uuid4()),
        "signal_id": signal_id,
        "actor": actor,
        "action": action,
        "payload": payload,
        "created_at": timestamp,
        "prev_hash": state["head_hash"],
    }
    record["payload_hash"] = audit_payload_hash(record)
    connection.execute(sa.insert(audit_log).values(**record))
    connection.execute(
        sa.update(audit_chain_state)
        .where(audit_chain_state.c.state_id == 1)
        .values(head_sequence=sequence, head_hash=record["payload_hash"])
    )
    return record


def verify_audit_chain(engine: Engine) -> dict[str, Any]:
    with engine.connect() as connection:
        records = connection.execute(
            sa.select(audit_log).order_by(audit_log.c.sequence.asc())
        ).mappings()
        expected_sequence = 1
        previous_hash = GENESIS_HASH
        count = 0
        for record in records:
            row = dict(record)
            sequence = int(row["sequence"])
            if sequence != expected_sequence:
                raise AuditChainError(
                    f"Audit chain sequence break at {sequence}; expected {expected_sequence}."
                )
            if row["prev_hash"] != previous_hash:
                raise AuditChainError(f"Audit chain previous hash mismatch at {sequence}.")
            computed_hash = audit_payload_hash(row)
            if row["payload_hash"] != computed_hash:
                raise AuditChainError(f"Audit payload hash mismatch at sequence {sequence}.")
            previous_hash = row["payload_hash"]
            expected_sequence += 1
            count += 1

        state = connection.execute(
            sa.select(
                audit_chain_state.c.head_sequence,
                audit_chain_state.c.head_hash,
            ).where(audit_chain_state.c.state_id == 1)
        ).mappings().one_or_none()
        head_sequence = count if state is None else int(state["head_sequence"])
        head_hash = GENESIS_HASH if state is None else state["head_hash"]
        if head_sequence != count or head_hash != previous_hash:
            raise AuditChainError("Audit chain head does not match the final log entry.")

    return {"valid": True, "entries": count, "head_hash": previous_hash}
