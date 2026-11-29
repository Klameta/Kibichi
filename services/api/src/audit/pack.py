from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import json
import os
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from kibichi_api.models import (
    config_versions,
    decisions,
    model_versions,
    score_events,
    signals,
    transcripts,
)
from kibichi_api.realtime import EVENT_STREAM
from sqlalchemy.engine import Engine

from .chain import canonical_json_bytes
from .crypto_signatures import sign_envelopes, signing_key_specs, verify_envelopes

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
            value = value.replace(tzinfo=UTC)
        else:
            value = value.astimezone(UTC)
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
            raise AuditPackError(
                "AUDIT_SIGNING_KEY is not a valid PEM private key."
            ) from error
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


def _transcript_for_signal(
    redis_client, signal_id: str, database_rows=None
) -> dict[str, Any]:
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
        signal_row = (
            connection.execute(
                sa.select(signals).where(signals.c.signal_id == normalized_signal_id)
            )
            .mappings()
            .one_or_none()
        )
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
                .order_by(
                    score_events.c.created_at.asc(), score_events.c.score_event_id.asc()
                )
            )
        )
        decision_row = (
            connection.execute(
                sa.select(decisions)
                .where(decisions.c.signal_id == normalized_signal_id)
                .order_by(decisions.c.created_at.desc(), decisions.c.decision_id.desc())
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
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
    try:
        signing_specs = signing_key_specs(signing_key)
    except (TypeError, ValueError) as error:
        raise AuditPackError(
            "Could not load the configured audit signing keys."
        ) from error
    if not signing_specs:
        raise AuditPackError(
            "AUDIT_SIGNING_KEY or AUDIT_SIGNING_KEYS_JSON is not configured."
        )
    signature_metadata = [
        {"v": 2, "alg": spec["alg"], "kid": spec["kid"]} for spec in signing_specs
    ]
    manifest = {
        "format": "kibichi-audit-pack-v2",
        "v": 2,
        "signal_id": normalized_signal_id,
        "created_at": datetime.now(UTC).isoformat(timespec="microseconds"),
        "signature_algorithm": "multiple",
        "signatures": signature_metadata,
        "signer_public_keys_sha256": {
            spec["kid"]: hashlib.sha256(spec["public_key"]).hexdigest()
            for spec in signing_specs
        },
        "files": {
            filename: hashlib.sha256(content).hexdigest()
            for filename, content in sorted(contents.items())
        },
    }
    manifest_bytes = _json_bytes(manifest)
    signatures = sign_envelopes(manifest_bytes, signing_specs)
    public_key_data = {
        "keys": {
            spec["kid"]: base64.b64encode(spec["public_key"]).decode("ascii")
            for spec in signing_specs
        }
    }
    signature_data = {"signatures": signatures}

    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, content in contents.items():
            archive.writestr(filename, content)
        archive.writestr(MANIFEST_FILE, manifest_bytes)
        archive.writestr(SIGNATURE_FILE, _json_bytes(signature_data))
        archive.writestr(PUBLIC_KEY_FILE, _json_bytes(public_key_data))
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
                raise AuditPackError(
                    "Pack contains missing, duplicate, or unexpected files."
                )
            if (
                sum(item.file_size for item in archive.infolist())
                > MAX_PACK_UNCOMPRESSED_BYTES
            ):
                raise AuditPackError("Pack exceeds the maximum uncompressed size.")
            if any(item.file_size > MAX_PACK_FILE_BYTES for item in archive.infolist()):
                raise AuditPackError(
                    "Pack contains a file larger than the allowed limit."
                )
            corrupt = archive.testzip()
            if corrupt:
                raise AuditPackError(f"ZIP CRC check failed for {corrupt}.")
            contents = {filename: archive.read(filename) for filename in PACK_FILES}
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
        expected_hashes = manifest.get("files")
        if not isinstance(expected_hashes, dict) or set(expected_hashes) != set(
            PACK_FILES
        ):
            raise AuditPackError("Manifest file inventory is invalid.")
        for filename, content in contents.items():
            actual_hash = hashlib.sha256(content).hexdigest()
            if not hmac_compare(actual_hash, expected_hashes[filename]):
                raise AuditPackError(f"File hash mismatch: {filename}.")
        if manifest.get("format") == "kibichi-audit-pack-v1":
            if manifest.get("signature_algorithm") != "Ed25519":
                raise AuditPackError("Unsupported manifest signature algorithm.")
            if len(public_key_bytes) != 32 or len(signature) != 64:
                raise AuditPackError(
                    "Manifest public key or signature has an invalid size."
                )
            fingerprint = hashlib.sha256(public_key_bytes).hexdigest()
            if not hmac_compare(
                fingerprint, manifest.get("signer_public_key_sha256", "")
            ):
                raise AuditPackError(
                    "Manifest signer fingerprint does not match its public key."
                )
            Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(
                signature,
                manifest_bytes,
            )
        elif manifest.get("format") == "kibichi-audit-pack-v2":
            if (
                manifest.get("v") != 2
                or manifest.get("signature_algorithm") != "multiple"
            ):
                raise AuditPackError("Unsupported v2 audit pack metadata.")
            signature_data = json.loads(signature)
            public_data = json.loads(public_key_bytes)
            if (
                not isinstance(signature_data, dict)
                or canonical_json_bytes(signature_data) != signature
                or not isinstance(public_data, dict)
                or canonical_json_bytes(public_data) != public_key_bytes
            ):
                raise AuditPackError(
                    "Audit signature files are not canonical JSON objects."
                )
            envelopes = signature_data.get("signatures")
            encoded_keys = public_data.get("keys")
            signature_metadata = manifest.get("signatures")
            fingerprints = manifest.get("signer_public_keys_sha256")
            if (
                not isinstance(envelopes, list)
                or not envelopes
                or not isinstance(encoded_keys, dict)
                or not isinstance(signature_metadata, list)
                or not isinstance(fingerprints, dict)
                or len(envelopes) != len(signature_metadata)
                or set(encoded_keys) != set(fingerprints)
            ):
                raise AuditPackError(
                    "Audit pack signatures or public keys are incomplete."
                )
            public_keys = {}
            for kid, encoded_key in encoded_keys.items():
                if not isinstance(kid, str) or not isinstance(encoded_key, str):
                    raise AuditPackError("Audit public-key entries are invalid.")
                public_key = base64.b64decode(encoded_key, validate=True)
                public_keys[kid] = public_key
                fingerprint = hashlib.sha256(public_key).hexdigest()
                if not hmac_compare(fingerprint, fingerprints.get(kid)):
                    raise AuditPackError(
                        f"Audit signer fingerprint mismatch for kid {kid!r}."
                    )
            for envelope, metadata in zip(envelopes, signature_metadata, strict=True):
                if (
                    not isinstance(envelope, dict)
                    or not isinstance(metadata, dict)
                    or any(
                        envelope.get(key) != metadata.get(key)
                        for key in ("v", "alg", "kid")
                    )
                ):
                    raise AuditPackError(
                        "Audit signature metadata does not match its envelope."
                    )
            if verify_envelopes(envelopes, public_keys, manifest_bytes) != len(
                envelopes
            ):
                raise AuditPackError("Not all audit-pack signatures could be verified.")
        else:
            raise AuditPackError("Unsupported audit pack format.")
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
