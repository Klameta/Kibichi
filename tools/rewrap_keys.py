from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import os
import time
from typing import Any

import sqlalchemy as sa
from audit.chain import append_audit_record
from kibichi_api.models import calls, crypto_rewrap_state, signals
from kibichi_crypto import AES_256_GCM_ENVELOPE, rewrap_data_key
from kibichi_crypto.policy import load_crypto_policy

logger = logging.getLogger("crypto-rewrap")
JOB_ID = "data-key-rewrap-v1"
TABLE_PHASES = (
    ("signals", signals, "signal_id", "payload"),
    ("calls", calls, "call_id", "call_metadata"),
)


def _arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Rewrap stored AES data keys without decrypting payload ciphertexts."
        )
    )
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--rate-limit-per-second", type=float, default=10.0)
    parser.add_argument(
        "--aad",
        default=os.environ.get("CRYPTO_ENVELOPE_AAD", ""),
        help="Exact external AAD used when the stored envelope was created.",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help=(
            "Rescan from the first record; already rewrapped records remain unchanged."
        ),
    )
    return parser.parse_args(argv)


def _load_keys() -> dict[str, bytes]:
    raw = os.environ.get("CRYPTO_MASTER_KEYS_JSON")
    if not raw:
        raise ValueError(
            "CRYPTO_MASTER_KEYS_JSON must contain the old and active AES keyring."
        )
    try:
        configured = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("CRYPTO_MASTER_KEYS_JSON is not valid JSON.") from error
    if not isinstance(configured, dict):
        raise ValueError("CRYPTO_MASTER_KEYS_JSON must be a JSON object.")
    keys: dict[str, bytes] = {}
    for kid, encoded in configured.items():
        if not isinstance(kid, str) or not isinstance(encoded, str):
            raise ValueError(
                "Each master-key entry must map a key ID to base64 key bytes."
            )
        try:
            keys[kid] = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError(f"Master key {kid!r} is not valid base64.") from error
        if len(keys[kid]) != 32:
            raise ValueError(f"Master key {kid!r} must contain 32 bytes.")
    return keys


def _rewrap_document(
    value: Any,
    keys: dict[str, bytes],
    active_kid: str,
    aad: bytes,
) -> tuple[Any, int]:
    if isinstance(value, dict):
        if value.get("alg") == AES_256_GCM_ENVELOPE:
            version = value.get("v")
            wrapped_key = value.get("wrapped_key")
            if version == 1:
                wrapped_kid = value.get("kid")
            elif version == 2 and isinstance(wrapped_key, dict):
                wrapped_kid = wrapped_key.get("kid")
            else:
                wrapped_kid = None
            if version == 2 and wrapped_kid == active_kid:
                return value, 0
            if (
                version not in {1, 2}
                or not isinstance(wrapped_kid, str)
                or wrapped_kid not in keys
            ):
                if version not in {1, 2}:
                    return value, 0
                raise ValueError(
                    f"No old master key is available for kid {wrapped_kid!r}."
                )
            return (
                rewrap_data_key(
                    value, keys[wrapped_kid], active_kid, keys[active_kid], aad=aad
                ),
                1,
            )
        changed = 0
        document = {}
        for key, child in value.items():
            document[key], count = _rewrap_document(child, keys, active_kid, aad)
            changed += count
        return document, changed
    if isinstance(value, list):
        changed = 0
        items = []
        for child in value:
            updated, count = _rewrap_document(child, keys, active_kid, aad)
            items.append(updated)
            changed += count
        return items, changed
    return value, 0


def _run_batch(
    engine: sa.Engine,
    *,
    phase: str,
    last_record_id: str | None,
    batch_size: int,
    keys: dict[str, bytes],
    active_kid: str,
    aad: bytes,
) -> tuple[str, str | None, int, int, bool]:
    phase_index = next(
        (index for index, (name, *_rest) in enumerate(TABLE_PHASES) if name == phase),
        None,
    )
    if phase_index is None:
        if phase == "done":
            return phase, last_record_id, 0, 0, True
        raise ValueError(f"Unknown rewrap phase {phase!r}.")
    _, table, id_name, document_name = TABLE_PHASES[phase_index]
    id_column = table.c[id_name]
    document_column = table.c[document_name]

    with engine.begin() as connection:
        state = (
            connection.execute(
                sa.select(crypto_rewrap_state)
                .where(crypto_rewrap_state.c.job_id == JOB_ID)
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if state is None:
            connection.execute(
                sa.insert(crypto_rewrap_state).values(
                    job_id=JOB_ID,
                    phase=phase,
                    last_record_id=last_record_id,
                    completed=False,
                )
            )
        rows = (
            connection.execute(
                sa.select(id_column, document_column)
                .where(id_column > last_record_id if last_record_id else sa.true())
                .order_by(id_column.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .all()
        )
        updated_count = 0
        next_id = last_record_id
        for row in rows:
            next_id = row[id_name]
            updated_document, changed = _rewrap_document(
                row[document_name],
                keys,
                active_kid,
                aad,
            )
            if changed:
                connection.execute(
                    sa.update(table)
                    .where(id_column == next_id)
                    .values({document_name: updated_document})
                )
                updated_count += changed

        completed_phase = len(rows) < batch_size
        next_phase = phase
        if completed_phase:
            next_phase = (
                TABLE_PHASES[phase_index + 1][0]
                if phase_index + 1 < len(TABLE_PHASES)
                else "done"
            )
            next_id = None
        is_complete = next_phase == "done"
        connection.execute(
            sa.update(crypto_rewrap_state)
            .where(crypto_rewrap_state.c.job_id == JOB_ID)
            .values(
                phase=next_phase,
                last_record_id=next_id,
                completed=is_complete,
                updated_at=sa.func.now(),
            )
        )
        append_audit_record(
            connection,
            signal_id=None,
            actor="crypto-rewrap",
            action="crypto.keys.rewrapped",
            payload={
                "job_id": JOB_ID,
                "table": phase,
                "records_scanned": len(rows),
                "envelopes_rewrapped": updated_count,
                "completed": is_complete,
            },
        )
    return next_phase, next_id, len(rows), updated_count, is_complete


def main(argv: list[str] | None = None) -> int:
    arguments = _arguments(argv)
    if arguments.batch_size < 1:
        raise ValueError("--batch-size must be positive.")
    if arguments.rate_limit_per_second <= 0:
        raise ValueError("--rate-limit-per-second must be positive.")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL is required.")
    keys = _load_keys()
    policy = load_crypto_policy()
    data_policy = policy["purposes"]["data_at_rest"]
    active_kid = data_policy["active_kid"]
    if not isinstance(active_kid, str) or active_kid not in keys:
        raise ValueError("The active data-at-rest key is not available in the keyring.")

    engine = sa.create_engine(database_url, pool_pre_ping=True)
    lock_connection = None
    try:
        with engine.connect() as connection:
            if connection.dialect.name != "postgresql":
                raise ValueError("Key rewrapping requires PostgreSQL row locking.")
        lock_connection = engine.connect()
        lock_connection.execute(
            sa.text("SELECT pg_advisory_lock(hashtext(:job_id))"),
            {"job_id": JOB_ID},
        )
        lock_connection.commit()
        with engine.connect() as connection:
            state = (
                connection.execute(
                    sa.select(crypto_rewrap_state).where(
                        crypto_rewrap_state.c.job_id == JOB_ID
                    )
                )
                .mappings()
                .one_or_none()
            )
        if arguments.restart and state is not None:
            with engine.begin() as connection:
                connection.execute(
                    sa.update(crypto_rewrap_state)
                    .where(crypto_rewrap_state.c.job_id == JOB_ID)
                    .values(
                        phase=TABLE_PHASES[0][0],
                        last_record_id=None,
                        completed=False,
                        updated_at=sa.func.now(),
                    )
                )
            state = None
        phase = state["phase"] if state is not None else TABLE_PHASES[0][0]
        last_record_id = state["last_record_id"] if state is not None else None
        complete = bool(state["completed"]) if state is not None else False

        while not complete:
            started = time.monotonic()
            processed_phase = phase
            phase, last_record_id, scanned, rewrapped, complete = _run_batch(
                engine,
                phase=phase,
                last_record_id=last_record_id,
                batch_size=arguments.batch_size,
                keys=keys,
                active_kid=active_kid,
                aad=arguments.aad.encode("utf-8"),
            )
            logger.info(
                "Crypto rewrap batch: table=%s scanned=%d rewrapped=%d complete=%s",
                processed_phase,
                scanned,
                rewrapped,
                complete,
            )
            delay = max(
                0.0,
                scanned / arguments.rate_limit_per_second
                - (time.monotonic() - started),
            )
            if not complete and delay:
                time.sleep(delay)
        logger.info("Crypto rewrap completed.")
        return 0
    finally:
        if lock_connection is not None:
            try:
                lock_connection.execute(
                    sa.text("SELECT pg_advisory_unlock(hashtext(:job_id))"),
                    {"job_id": JOB_ID},
                )
                lock_connection.commit()
            finally:
                lock_connection.close()
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    raise SystemExit(main())
