from __future__ import annotations

import base64
import binascii
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import uuid
import zipfile
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
import sqlalchemy as sa
from sqlalchemy.engine import Engine

from kibichi_api.models import (
    config_versions,
    decisions,
    model_versions,
    score_events,
    signals,
    transcripts,
)
from kibichi_api.realtime import EVENT_STREAM

from .chain import canonical_json_bytes

PACK_FILES = (
    "signal.json",
    "score_events.json",
    "decision.json",
    "model_versions.json",
    "config_versions.json",
    "transcript.json",
)
MANIFEST_FILE = "manifest.json"
SIGNATURE_FILE = "manifest.sig"
PUBLIC_KEY_FILE = "manifest.pub"
MAX_PACK_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_PACK_FILE_BYTES = 32 * 1024 * 1024


class AuditPackError(ValueError):
    pass


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        return value.isoformat(timespec="microseconds")
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _json_bytes(value: Any) -> bytes:
    return canonical_json_bytes(_jsonable(value))


def load_signing_key(value: str | None = None) -> Ed25519PrivateKey:
    configured = value if value is not None else os.environ.get("AUDIT_SIGNING_KEY", "")
    if not configured:
        raise AuditPackError("AUDIT_SIGNING_KEY is not configured.")
    if configured.startswith("-----BEGIN"):
        try:
            key = serialization.load_pem_private_key(
                configured.encode("ascii"),
                password=None,
            )
        except (ValueError, TypeError) as error:
            raise AuditPackError("AUDIT_SIGNING_KEY is not a valid PEM private key.") from error
        if not isinstance(key, Ed25519PrivateKey):
            raise AuditPackError("AUDIT_SIGNING_KEY must be an Ed25519 private key.")
        return key
    try:
        raw_key = base64.b64decode(configured, validate=True)
    except (ValueError, binascii.Error) as error:
        raise AuditPackError(
            "AUDIT_SIGNING_KEY must be base64 raw Ed25519 private key bytes or PEM."
        ) from error
    if len(raw_key) != 32:
        raise AuditPackError("Base64 AUDIT_SIGNING_KEY must decode to 32 bytes.")
    return Ed25519PrivateKey.from_private_bytes(raw_key)


def _mapping_rows(result) -> list[dict[str, Any]]:
    return [_jsonable(dict(row)) for row in result.mappings()]


def _transcript_for_signal(redis_client, signal_id: str, database_rows=None) -> dict[str, Any]:
    partials = []
    if database_rows:
        partials = [_jsonable(row["payload"]) for row in database_rows]
    else:
        for _, fields in redis_client.xrange(EVENT_STREAM):
            raw = fields.get("event", fields.get(b"event"))
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if (
                isinstance(event, dict)
                and event.get("type") == "transcript.partial"
                and event.get("signal_id") == signal_id
            ):
                partials.append(event)
    latest = partials[-1] if partials else None
    return {
        "signal_id": signal_id,
        "text": latest["transcript"] if latest else "",
        "language": latest["language"] if latest else None,
        "partials": partials,
    }


def create_audit_pack(
    engine: Engine,
    redis_client,
    signal_id: str,
    *,
    signing_key: Ed25519PrivateKey | None = None,
) -> bytes:
    try:
        normalized_signal_id = str(uuid.UUID(signal_id))
    except ValueError as error:
        raise AuditPackError("signal_id must be a UUID.") from error

    with engine.connect() as connection:
        signal_row = connection.execute(
            sa.select(signals).where(signals.c.signal_id == normalized_signal_id)
        ).mappings().one_or_none()
        if signal_row is None:
            raise LookupError(f"Signal {normalized_signal_id} was not found.")
        signal_data = _jsonable(
            {
                field: signal_row[field]
                for field in (
                    "signal_id",
                    "device_id",
                    "observed_at",
                    "received_at",
                    "payload",
                    "flags",
                    "scoring_evidence",
                )
            }
        )
        score_rows = _mapping_rows(
            connection.execute(
                sa.select(score_events)
                .where(score_events.c.call_id == normalized_signal_id)
                .order_by(score_events.c.created_at.asc(), score_events.c.score_event_id.asc())
            )
        )
        decision_row = connection.execute(
            sa.select(decisions)
            .where(decisions.c.signal_id == normalized_signal_id)
            .order_by(decisions.c.created_at.desc(), decisions.c.decision_id.desc())
            .limit(1)
        ).mappings().one_or_none()
        decision_data = _jsonable(dict(decision_row)) if decision_row else None

        config_version_names = sorted(
            {
                row["config_version"]
                for row in score_rows
                if row.get("config_version") is not None
            }
        )
        model_version_names = sorted(
            {
                row["model_version"]
                for row in score_rows
                if row.get("model_version") is not None
            }
        )
        config_data = (
            _mapping_rows(
                connection.execute(
                    sa.select(config_versions)
                    .where(config_versions.c.version.in_(config_version_names))
                    .order_by(config_versions.c.config_name, config_versions.c.version)
                )
            )
            if config_version_names
            else []
        )
        model_data = (
            _mapping_rows(
                connection.execute(
                    sa.select(model_versions)
                    .where(model_versions.c.version.in_(model_version_names))
                    .order_by(model_versions.c.model_name, model_versions.c.version)
                )
            )
            if model_version_names
            else []
        )
        transcript_rows = _mapping_rows(
            connection.execute(
                sa.select(transcripts)
                .where(transcripts.c.signal_id == normalized_signal_id)
                .order_by(
                    transcripts.c.created_at.asc(),
                    transcripts.c.transcript_event_id.asc(),
                )
            )
        )
        known_config_versions = {row["version"] for row in config_data}
        config_data.extend(
            {
                "config_name": "unregistered",
                "version": version,
                "checksum": None,
                "configuration": None,
                "created_at": None,
                "registered": False,
            }
            for version in config_version_names
            if version not in known_config_versions
        )
        known_model_versions = {row["version"] for row in model_data}
        model_data.extend(
            {
                "model_name": "unregistered",
                "version": version,
                "checksum": None,
                "details": None,
                "created_at": None,
                "registered": False,
            }
            for version in model_version_names
            if version not in known_model_versions
        )

    transcript_data = _transcript_for_signal(
        redis_client,
        normalized_signal_id,
        transcript_rows,
    )
    contents = {
        "signal.json": _json_bytes(signal_data),
        "score_events.json": _json_bytes(score_rows),
        "decision.json": _json_bytes(decision_data),
        "model_versions.json": _json_bytes(model_data),
        "config_versions.json": _json_bytes(config_data),
        "transcript.json": _json_bytes(transcript_data),
    }
    if signing_key is None:
        signing_key = load_signing_key()
    public_key = signing_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    manifest = {
        "format": "kibichi-audit-pack-v1",
        "signal_id": normalized_signal_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        "signature_algorithm": "Ed25519",
        "signer_public_key_sha256": hashlib.sha256(public_key).hexdigest(),
        "files": {
            filename: hashlib.sha256(content).hexdigest()
            for filename, content in sorted(contents.items())
        },
    }
    manifest_bytes = _json_bytes(manifest)
    signature = signing_key.sign(manifest_bytes)

    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, content in contents.items():
            archive.writestr(filename, content)
        archive.writestr(MANIFEST_FILE, manifest_bytes)
        archive.writestr(SIGNATURE_FILE, signature)
        archive.writestr(PUBLIC_KEY_FILE, public_key)
    return output.getvalue()


def verify_audit_pack(path: str | Path | bytes) -> dict[str, Any]:
    if isinstance(path, bytes):
        source = io.BytesIO(path)
    else:
        source = Path(path)
    try:
        with zipfile.ZipFile(source, mode="r") as archive:
            names = archive.namelist()
            expected_names = set(PACK_FILES) | {
                MANIFEST_FILE,
                SIGNATURE_FILE,
                PUBLIC_KEY_FILE,
            }
            if len(names) != len(set(names)) or set(names) != expected_names:
                raise AuditPackError("Pack contains missing, duplicate, or unexpected files.")
            if sum(item.file_size for item in archive.infolist()) > MAX_PACK_UNCOMPRESSED_BYTES:
                raise AuditPackError("Pack exceeds the maximum uncompressed size.")
            if any(item.file_size > MAX_PACK_FILE_BYTES for item in archive.infolist()):
                raise AuditPackError("Pack contains a file larger than the allowed limit.")
            corrupt = archive.testzip()
            if corrupt:
                raise AuditPackError(f"ZIP CRC check failed for {corrupt}.")
            contents = {
                filename: archive.read(filename)
                for filename in PACK_FILES
            }
            manifest_bytes = archive.read(MANIFEST_FILE)
            signature = archive.read(SIGNATURE_FILE)
            public_key_bytes = archive.read(PUBLIC_KEY_FILE)
    except (OSError, zipfile.BadZipFile, RuntimeError) as error:
        raise AuditPackError("Could not read the audit pack ZIP.") from error

    try:
        manifest = json.loads(manifest_bytes)
        if not isinstance(manifest, dict):
            raise AuditPackError("Manifest must be a JSON object.")
        if canonical_json_bytes(manifest) != manifest_bytes:
            raise AuditPackError("Manifest JSON is not canonical.")
        if manifest.get("format") != "kibichi-audit-pack-v1":
            raise AuditPackError("Unsupported audit pack format.")
        if manifest.get("signature_algorithm") != "Ed25519":
            raise AuditPackError("Unsupported manifest signature algorithm.")
        expected_hashes = manifest.get("files")
        if not isinstance(expected_hashes, dict) or set(expected_hashes) != set(PACK_FILES):
            raise AuditPackError("Manifest file inventory is invalid.")
        for filename, content in contents.items():
            actual_hash = hashlib.sha256(content).hexdigest()
            if not hmac_compare(actual_hash, expected_hashes[filename]):
                raise AuditPackError(f"File hash mismatch: {filename}.")
        if len(public_key_bytes) != 32 or len(signature) != 64:
            raise AuditPackError("Manifest public key or signature has an invalid size.")
        fingerprint = hashlib.sha256(public_key_bytes).hexdigest()
        if not hmac_compare(fingerprint, manifest.get("signer_public_key_sha256", "")):
            raise AuditPackError("Manifest signer fingerprint does not match its public key.")
        Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(
            signature,
            manifest_bytes,
        )
        signal_data = json.loads(contents["signal.json"])
        if not isinstance(signal_data, dict):
            raise AuditPackError("Signal file must be a JSON object.")
        if signal_data.get("signal_id") != manifest.get("signal_id"):
            raise AuditPackError("Manifest signal ID does not match the signal file.")
    except AuditPackError:
        raise
    except (ValueError, TypeError, KeyError, InvalidSignature) as error:
        raise AuditPackError("Audit pack verification failed.") from error
    return manifest


def hmac_compare(first: str, second: Any) -> bool:
    return isinstance(second, str) and hmac.compare_digest(first, second)
