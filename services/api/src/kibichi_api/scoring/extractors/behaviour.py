from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import hmac
import logging
import math
import os
from pathlib import Path
from typing import Any
import uuid

import sqlalchemy as sa
from sqlalchemy.engine import Connection
import yaml

from ...models import accounts, decisions, devices
from ..combiner import CONFIG_DIRECTORY, GroupResult, Reason

BEHAVIOUR_CONFIG_PATH = CONFIG_DIRECTORY / "behaviour.yaml"
EMBEDDING_DIMENSIONS = 384
logger = logging.getLogger(__name__)

_REGISTRATION_ALIASES = {
    "identity_verified": "verified",
    "verified_identity": "verified",
    "phone_verified": "phone",
    "email_verified": "email",
    "text_only": "anonymous",
    "none": "anonymous",
}
_ATTESTATION_PASSED = {"pass", "passed", "valid", "verified", "true"}
_ATTESTATION_FAILED = {"fail", "failed", "invalid", "rejected", "false"}


@lru_cache(maxsize=8)
def _redis_for_url(redis_url: str):
    from redis import Redis

    return Redis.from_url(redis_url, decode_responses=True)


def _neutral(code: str, message: str) -> GroupResult:
    return GroupResult(
        phi=0.0,
        confidence=0.0,
        available=False,
        reasons=[Reason(code=code, message=message, group="behaviour")],
    )


def _field(source: Any, name: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def _load_config() -> dict[str, Any]:
    configuration = yaml.safe_load(
        BEHAVIOUR_CONFIG_PATH.read_text(encoding="utf-8")
    )
    if not isinstance(configuration, dict):
        raise ValueError("Behaviour configuration must be a YAML mapping.")
    weights = configuration.get("feature_weights")
    required_features = {
        "registration_level",
        "device_attestation",
        "account_age",
        "report_outcomes",
        "burst",
        "near_duplicate",
    }
    if (
        not isinstance(weights, dict)
        or set(weights) != required_features
        or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value <= 0
            for value in weights.values()
        )
    ):
        raise ValueError("Behaviour feature weights are incomplete or invalid.")
    return configuration


def _as_datetime(value: Any) -> datetime | None:
    try:
        if isinstance(value, datetime):
            moment = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            moment = datetime.fromtimestamp(value, tz=timezone.utc)
        elif isinstance(value, str):
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            return None
    except (OverflowError, OSError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _normalized_registration(value: Any) -> str:
    if not isinstance(value, str):
        return "anonymous"
    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    normalized = _REGISTRATION_ALIASES.get(normalized, normalized)
    return normalized if normalized in {"verified", "phone", "email"} else "anonymous"


def _registration_observation(
    registration_level: Any,
    configuration: Mapping[str, Any],
) -> tuple[float, str, str]:
    normalized = _normalized_registration(registration_level)
    prior = float(configuration["registration_priors"][normalized])
    return (
        prior,
        f"behaviour.registration.{normalized}",
        f"Reporter registration level is {normalized}.",
    )


def _attestation_observation(value: Any, configuration: Mapping[str, Any]):
    if isinstance(value, bool):
        status = "passed" if value else "failed"
    elif isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in _ATTESTATION_PASSED:
            status = "passed"
        elif normalized in _ATTESTATION_FAILED:
            status = "failed"
        else:
            return None
    else:
        return None
    prior = float(configuration["attestation_priors"][status])
    return (
        prior,
        f"behaviour.device_attestation.{status}",
        f"Device attestation {status}.",
    )


def _account_age_observation(
    created_at: Any,
    observed_at: datetime,
    configuration: Mapping[str, Any],
):
    created = _as_datetime(created_at)
    if created is None:
        return None
    age_days = (observed_at - created).total_seconds() / 86400
    if not math.isfinite(age_days) or age_days < 0:
        return None
    if age_days < 1:
        bucket = "under_1_day"
    elif age_days < 7:
        bucket = "under_7_days"
    elif age_days < 30:
        bucket = "under_30_days"
    else:
        bucket = "established"
    prior = float(configuration["account_age_priors"][bucket])
    return (
        prior,
        f"behaviour.account_age.{bucket}",
        f"Account age is {age_days:.1f} days.",
    )


def _load_account_and_device(
    connection: Connection | None,
    account_id: str | None,
    device_id: str | None,
) -> tuple[str | None, Any, Any]:
    registration_level = None
    account_created_at = None
    attestation_status = None
    if connection is None:
        return account_id, registration_level, (account_created_at, attestation_status)

    with connection.begin_nested():
        if device_id:
            device_row = connection.execute(
                sa.select(
                    devices.c.account_id,
                    devices.c.attestation_status,
                ).where(devices.c.device_id == device_id)
            ).mappings().one_or_none()
            if device_row is not None:
                account_id = account_id or device_row["account_id"]
                attestation_status = device_row["attestation_status"]

        if account_id:
            account_row = connection.execute(
                sa.select(
                    accounts.c.registration_level,
                    accounts.c.created_at,
                ).where(accounts.c.account_id == account_id)
            ).mappings().one_or_none()
            if account_row is not None:
                registration_level = account_row["registration_level"]
                account_created_at = account_row["created_at"]
    return account_id, registration_level, (account_created_at, attestation_status)


def _load_decisions(
    connection: Connection | None,
    account_id: str | None,
    device_id: str | None,
) -> list[Any]:
    if connection is None or not (account_id or device_id):
        return []
    filters = []
    if account_id:
        filters.append(decisions.c.account_id == account_id)
    if device_id:
        filters.append(decisions.c.device_id == device_id)
    statement = (
        sa.select(decisions.c.outcome)
        .where(sa.or_(*filters))
        .order_by(decisions.c.created_at.desc())
        .limit(50)
    )
    with connection.begin_nested():
        return [row.outcome for row in connection.execute(statement)]


def _decision_observation(
    outcomes: Sequence[Any],
    configuration: Mapping[str, Any],
):
    outcome_config = configuration["decision_outcomes"]
    genuine = {str(value).casefold() for value in outcome_config["genuine"]}
    negative_outcomes = {
        str(value).casefold() for value in outcome_config["negative"]
    }
    positive = 0
    negative = 0
    for outcome in outcomes:
        value = _field(outcome, "outcome", outcome)
        if isinstance(value, str):
            normalized = value.strip().casefold()
            positive += normalized in genuine
            negative += normalized in negative_outcomes
    count = positive + negative
    if count == 0:
        return None
    prior = (positive - negative) / (count + 2.0)
    return (
        max(-1.0, min(1.0, prior)),
        "behaviour.report_outcomes",
        f"Past decisions: {positive} genuine and {negative} false outcomes.",
    )


def _scope_digest(dimension: str, value: str) -> str:
    secret = (
        os.environ.get("BEHAVIOUR_HASH_SECRET")
        or os.environ.get("REDIS_URL")
        or "kibichi-behaviour"
    ).encode("utf-8")
    digest = hmac.new(
        secret,
        f"{dimension}:{value}".encode("utf-8"),
        hashlib.sha256,
    )
    return digest.hexdigest()


def _record_burst(
    redis_client: Any,
    dimension: str,
    value: str,
    observed_at: datetime,
    burst_config: Mapping[str, Any],
) -> int:
    window_seconds = int(burst_config["window_seconds"])
    now_ms = int(observed_at.timestamp() * 1000)
    key = f"behaviour:burst:{dimension}:{_scope_digest(dimension, value)}"
    pipeline = redis_client.pipeline(transaction=True)
    pipeline.zremrangebyscore(key, "-inf", now_ms - window_seconds * 1000)
    pipeline.zadd(key, {str(uuid.uuid4()): now_ms})
    pipeline.zcard(key)
    pipeline.expire(key, window_seconds + 1)
    result = pipeline.execute()
    return int(result[2])


def _burst_observations(
    redis_client: Any,
    scopes: Mapping[str, str | None],
    observed_at: datetime,
    configuration: Mapping[str, Any],
) -> list[tuple[float, str, str]]:
    burst_config = configuration["burst"]
    observations = []
    for dimension, identifier in scopes.items():
        if not identifier:
            continue
        try:
            count = _record_burst(
                redis_client,
                dimension,
                identifier,
                observed_at,
                burst_config,
            )
        except Exception:
            logger.exception("Behaviour burst lookup failed for %s.", dimension)
            continue
        threshold = int(burst_config["thresholds"][dimension])
        if count > threshold:
            observations.append(
                (
                    float(burst_config["priors"][dimension]),
                    f"behaviour.burst.{dimension}",
                    f"{count} reports from this {dimension} within "
                    f"{burst_config['window_seconds']} seconds.",
                )
            )
    return observations


@lru_cache(maxsize=2)
def _load_onnx_encoder(model_path: str, tokenizer_path: str):
    if not Path(model_path).is_file() or not Path(tokenizer_path).is_file():
        return None
    import numpy as np
    import onnxruntime
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(tokenizer_path)
    tokenizer.enable_truncation(max_length=512)
    session = onnxruntime.InferenceSession(
        model_path,
        providers=["CPUExecutionProvider"],
    )
    return session, tokenizer, np


def _encode_with_onnx(text: str) -> Sequence[float] | None:
    model_path = os.environ.get("BEHAVIOUR_ONNX_MODEL_PATH", "")
    tokenizer_path = os.environ.get("BEHAVIOUR_TOKENIZER_PATH", "")
    if not model_path or not tokenizer_path:
        return None
    try:
        encoder = _load_onnx_encoder(model_path, tokenizer_path)
        if encoder is None:
            return None
        session, tokenizer, np = encoder
        encoded = tokenizer.encode(text)
        ids = np.asarray([encoded.ids], dtype=np.int64)
        mask = np.asarray([encoded.attention_mask], dtype=np.int64)
        available_inputs = {item.name for item in session.get_inputs()}
        inputs = {}
        if "input_ids" in available_inputs:
            inputs["input_ids"] = ids
        if "attention_mask" in available_inputs:
            inputs["attention_mask"] = mask
        if "token_type_ids" in available_inputs:
            inputs["token_type_ids"] = np.zeros_like(ids)
        outputs = session.run(None, inputs)
        if not outputs:
            return None
        vector = np.asarray(outputs[0], dtype=np.float32)
        if vector.ndim == 3:
            token_mask = mask[:, :, None].astype(np.float32)
            vector = (vector * token_mask).sum(axis=1) / np.maximum(
                token_mask.sum(axis=1),
                1.0,
            )
        if vector.ndim != 2 or vector.shape[0] != 1:
            return None
        return vector[0].tolist()
    except Exception:
        logger.exception("ONNX text embedding failed.")
        return None


def _normalized_embedding(
    text: str,
    embedder: Callable[[str], Sequence[float] | None],
) -> list[float] | None:
    try:
        values = embedder(text)
        if values is None or len(values) != EMBEDDING_DIMENSIONS:
            return None
        vector = [float(value) for value in values]
    except Exception:
        return None
    if any(not math.isfinite(value) for value in vector):
        return None
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0 or not math.isfinite(norm):
        return None
    return [value / norm for value in vector]


def _vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(format(value, ".9g") for value in vector) + "]"


def _near_duplicate_observation(
    connection: Connection | None,
    signal_id: str | None,
    query_embedding: Sequence[float],
    passage_embedding: Sequence[float] | None,
    observed_at: datetime,
    configuration: Mapping[str, Any],
):
    if connection is None or connection.dialect.name != "postgresql":
        return None

    if signal_id and passage_embedding is not None:
        try:
            with connection.begin_nested():
                connection.execute(
                    sa.text(
                        "UPDATE signals "
                        "SET text_embedding = CAST(:embedding AS vector) "
                        "WHERE signal_id = :signal_id"
                    ),
                    {
                        "embedding": _vector_literal(passage_embedding),
                        "signal_id": signal_id,
                    },
                )
        except Exception:
            logger.exception("Could not persist the report text embedding.")

    duplicate_config = configuration["near_duplicate"]
    since = observed_at - timedelta(hours=float(duplicate_config["lookback_hours"]))
    exclusion = "AND signal_id <> :signal_id" if signal_id else ""
    parameters = {
        "embedding": _vector_literal(query_embedding),
        "since": since,
    }
    if signal_id:
        parameters["signal_id"] = signal_id
    try:
        with connection.begin_nested():
            similarity = connection.execute(
                sa.text(
                    "SELECT 1 - (text_embedding <=> CAST(:embedding AS vector)) "
                    "AS similarity FROM signals "
                    "WHERE text_embedding IS NOT NULL AND received_at >= :since "
                    f"{exclusion} "
                    "ORDER BY text_embedding <=> CAST(:embedding AS vector) "
                    "LIMIT 1"
                ),
                parameters,
            ).scalar_one_or_none()
    except Exception:
        logger.exception("pgvector near-duplicate lookup failed.")
        return None

    if (
        similarity is None
        or not isinstance(similarity, (int, float))
        or not math.isfinite(similarity)
        or similarity < float(duplicate_config["minimum_similarity"])
    ):
        return None
    return (
        float(duplicate_config["prior"]),
        "behaviour.near_duplicate_text",
        f"Report text is a near-duplicate (cosine similarity {similarity:.3f}).",
    )


def extract_behaviour(
    report: Any = None,
    *,
    connection: Connection | None = None,
    redis_client: Any | None = None,
    account_id: str | None = None,
    device_id: str | None = None,
    ip_address: str | None = None,
    signal_id: str | None = None,
    registration_level: str | None = None,
    account_created_at: datetime | str | int | float | None = None,
    device_attestation: str | bool | None = None,
    past_decisions: Sequence[Any] | None = None,
    text: str | None = None,
    observed_at: datetime | str | int | float | None = None,
    embedding_fn: Callable[[str], Sequence[float] | None] | None = None,
) -> GroupResult:
    """Extract reporter and text behavior as bounded, explainable evidence."""
    try:
        configuration = _load_config()
        nested_report = _field(report, "report", {})
        text = (
            text
            or _field(report, "transcript")
            or _field(report, "text")
            or _field(report, "description")
            or _field(nested_report, "transcript")
            or _field(nested_report, "text")
            or _field(nested_report, "description")
        )
        observed_at = (
            observed_at
            if observed_at is not None
            else _field(
                report,
                "received_at",
                _field(report, "observed_at", _field(report, "timestamp")),
            )
        )
        observed_moment = _as_datetime(observed_at) or datetime.now(timezone.utc)

        try:
            account_id, db_registration, (db_created_at, db_attestation) = (
                _load_account_and_device(connection, account_id, device_id)
            )
        except Exception:
            logger.exception("Could not load reporter account or device evidence.")
            db_registration, db_created_at, db_attestation = None, None, None
        registration_level = registration_level or db_registration
        account_created_at = account_created_at or db_created_at
        device_attestation = (
            device_attestation
            if device_attestation is not None
            else db_attestation
        )
        if registration_level is None:
            registration_level = "anonymous"

        observations = [
            _registration_observation(registration_level, configuration)
        ]
        age_observation = _account_age_observation(
            account_created_at,
            observed_moment,
            configuration,
        )
        if age_observation is not None:
            observations.append(age_observation)
        attestation_observation = _attestation_observation(
            device_attestation,
            configuration,
        )
        if attestation_observation is not None:
            observations.append(attestation_observation)

        if past_decisions is None:
            try:
                past_decisions = _load_decisions(
                    connection,
                    account_id,
                    device_id,
                )
            except Exception:
                logger.exception("Could not load report decision history.")
                past_decisions = []
        decision_observation = _decision_observation(
            past_decisions,
            configuration,
        )
        if decision_observation is not None:
            observations.append(decision_observation)

        if redis_client is None and os.environ.get("REDIS_URL"):
            try:
                redis_client = _redis_for_url(os.environ["REDIS_URL"])
            except Exception:
                logger.exception("Could not configure Redis burst evidence.")
        if redis_client is not None:
            observations.extend(
                _burst_observations(
                    redis_client,
                    {
                        "account": account_id,
                        "device": device_id,
                        "ip": ip_address,
                    },
                    observed_moment,
                    configuration,
                )
            )

        if isinstance(text, str) and text.strip() and connection is not None:
            embedder = embedding_fn or _encode_with_onnx
            query_embedding = _normalized_embedding(
                f"query: {text.strip()}",
                embedder,
            )
            if query_embedding is not None:
                passage_embedding = _normalized_embedding(
                    f"passage: {text.strip()}",
                    embedder,
                )
                duplicate_observation = _near_duplicate_observation(
                    connection,
                    signal_id,
                    query_embedding,
                    passage_embedding,
                    observed_moment,
                    configuration,
                )
                if duplicate_observation is not None:
                    observations.append(duplicate_observation)

        weights = configuration["feature_weights"]
        def feature_weight(reason_code: str) -> float:
            feature_name = reason_code.split(".")[1]
            feature_name = {
                "registration": "registration_level",
                "near_duplicate_text": "near_duplicate",
            }.get(feature_name, feature_name)
            return float(weights[feature_name])

        weighted_total = sum(
            feature_weight(reason_code) * prior
            for prior, reason_code, _ in observations
        )
        active_weight = sum(
            feature_weight(reason_code)
            for _, reason_code, _ in observations
        )
        phi = max(-1.0, min(1.0, weighted_total / active_weight))
        confidence = min(1.0, active_weight / sum(weights.values()))
        reasons = [
            Reason(code=code, message=message, group="behaviour")
            for _, code, message in observations
        ]
        return GroupResult(
            phi=phi,
            confidence=confidence,
            available=True,
            reasons=reasons,
        )
    except Exception:
        logger.exception("Behaviour extraction failed; returning neutral evidence.")
        return _neutral(
            "behaviour.unavailable",
            "Behaviour evidence was unavailable; no negative evidence was added.",
        )
