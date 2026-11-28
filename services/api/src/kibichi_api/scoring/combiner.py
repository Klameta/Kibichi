from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Literal
import unicodedata

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
import yaml

from ..models import config_versions

CONFIG_DIRECTORY = next(
    (
        parent / "config"
        for parent in Path(__file__).resolve().parents
        if (parent / "config" / "scoring.yaml").is_file()
    ),
    Path.cwd() / "config",
)
SCORING_CONFIG_PATH = CONFIG_DIRECTORY / "scoring.yaml"
LIFE_THREAT_CONFIG_PATH = CONFIG_DIRECTORY / "lifethreat.yaml"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reason:
    code: str
    message: str
    group: str | None = None
    contribution_points: float = 0.0
    logit_contribution: float = 0.0


@dataclass(frozen=True)
class GroupResult:
    """phi is the model input; confidence is validated metadata from the group."""

    phi: float
    confidence: float
    available: bool
    reasons: list[Reason] = field(default_factory=list)


@dataclass(frozen=True)
class Score:
    value: float
    label: Literal[
        "credible",
        "needs_verification",
        "likely_false",
        "insufficient_data",
    ]
    reasons: list[Reason]
    missing_groups: list[str]
    config_version: str | None = None


@lru_cache(maxsize=8)
def _scoring_engine(database_url: str):
    return sa.create_engine(database_url, pool_pre_ping=True)


def _canonical_configuration(configuration: dict[str, Any]) -> str:
    return json.dumps(
        configuration,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _validate_scoring_configuration(configuration: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(configuration, dict):
        raise ValueError("Scoring configuration must be a YAML mapping.")
    required = {"version", "bias", "weights"}
    allowed = required | {"thresholds", "retention_periods"}
    if not required.issubset(configuration) or set(configuration) - allowed:
        raise ValueError("Scoring configuration has missing or unknown top-level fields.")
    configuration = dict(configuration)
    configuration.setdefault("thresholds", {"credible": 70, "needs_verification": 40})
    configuration.setdefault(
        "retention_periods",
        {"signals_days": 365, "transcripts_days": 90, "audit_log_days": 2555},
    )
    version = configuration.get("version")
    bias = configuration.get("bias")
    weights = configuration.get("weights")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("Scoring configuration needs a non-empty version.")
    if (
        not isinstance(bias, (int, float))
        or isinstance(bias, bool)
        or not math.isfinite(bias)
        or abs(bias) > 100
    ):
        raise ValueError("Scoring bias must be a finite number.")
    if not isinstance(weights, dict) or not weights:
        raise ValueError("Scoring configuration needs at least one group weight.")
    for group, weight in weights.items():
        if (
            not isinstance(group, str)
            or not group
            or not isinstance(weight, (int, float))
            or isinstance(weight, bool)
            or not math.isfinite(weight)
            or weight < 0
            or weight > 100
        ):
            raise ValueError("Group weights must have names and finite values in [0, 100].")

    thresholds = configuration["thresholds"]
    if (
        not isinstance(thresholds, dict)
        or set(thresholds) != {"credible", "needs_verification"}
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in thresholds.values())
        or not 0 <= thresholds["needs_verification"] < thresholds["credible"] <= 100
    ):
        raise ValueError("Scoring thresholds must satisfy 0 <= needs_verification < credible <= 100.")

    retention = configuration["retention_periods"]
    required_retention = {"signals_days", "transcripts_days", "audit_log_days"}
    if (
        not isinstance(retention, dict)
        or set(retention) != required_retention
        or any(type(value) is not int or not 1 <= value <= 36500 for value in retention.values())
    ):
        raise ValueError("Retention periods must be integer day counts in [1, 36500].")

    canonical = _canonical_configuration(configuration).encode("utf-8")
    return configuration, hashlib.sha256(canonical).hexdigest()


def _load_scoring_config() -> tuple[dict[str, Any], str]:
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        engine = _scoring_engine(database_url)
        with engine.connect() as connection:
            active_configuration = connection.execute(
                sa.select(config_versions.c.configuration)
                .where(
                    config_versions.c.config_name == "scoring",
                    config_versions.c.status == "active",
                    config_versions.c.submitted_by.is_not(None),
                )
                .order_by(config_versions.c.approved_at.desc())
                .limit(1)
            ).scalar_one_or_none()
        if active_configuration is not None:
            return _validate_scoring_configuration(active_configuration)

    return _validate_scoring_configuration(yaml.safe_load(SCORING_CONFIG_PATH.read_bytes()))


def _persist_config_version(configuration: dict[str, Any], checksum: str) -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        return

    engine = _scoring_engine(database_url)
    config_name = "scoring"
    version = configuration["version"]
    dialect = engine.dialect.name
    values = {
        "config_name": config_name,
        "version": version,
        "checksum": checksum,
        "configuration": configuration,
    }

    with engine.begin() as connection:
        if dialect == "postgresql":
            statement = (
                postgresql.insert(config_versions)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=[
                        config_versions.c.config_name,
                        config_versions.c.version,
                    ]
                )
            )
        elif dialect == "sqlite":
            statement = (
                sqlite.insert(config_versions)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=[
                        config_versions.c.config_name,
                        config_versions.c.version,
                    ]
                )
            )
        else:
            statement = sa.insert(config_versions).values(**values)
        connection.execute(statement)
        stored_checksum = connection.execute(
            sa.select(config_versions.c.checksum).where(
                config_versions.c.config_name == config_name,
                config_versions.c.version == version,
            )
        ).scalar_one()
        if stored_checksum != checksum:
            raise ValueError("A scoring version cannot be reused for changed configuration.")
        connection.execute(
            sa.update(config_versions)
            .where(
                config_versions.c.config_name == config_name,
                config_versions.c.status == "active",
                config_versions.c.submitted_by.is_(None),
                config_versions.c.version != version,
            )
            .values(status="superseded")
        )


def _get_field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _validate_group_result(value: Any) -> tuple[float, float, bool, list[Any]]:
    phi = _get_field(value, "phi")
    confidence = _get_field(value, "confidence")
    available = _get_field(value, "available")
    reasons = _get_field(value, "reasons", [])

    if (
        not isinstance(phi, (int, float))
        or isinstance(phi, bool)
        or not math.isfinite(phi)
        or not -1 <= phi <= 1
    ):
        raise ValueError("Group phi must be a finite number in [-1, 1].")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise ValueError("Group confidence must be a finite number in [0, 1].")
    if not isinstance(available, bool):
        raise ValueError("Group available must be a boolean.")
    if not isinstance(reasons, list):
        raise ValueError("Group reasons must be a list.")
    return float(phi), float(confidence), available, reasons


def _coerce_reason(value: Any, group: str) -> tuple[str, str]:
    if isinstance(value, str):
        return group, value
    code = _get_field(value, "code", group)
    message = _get_field(
        value,
        "message",
        _get_field(value, "reason", _get_field(value, "text", str(value))),
    )
    return str(code), str(message)


def _logistic(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _insufficient_data(groups: Any, config_version: str | None = None) -> Score:
    try:
        missing_groups = sorted(str(group) for group in groups)
    except Exception:
        missing_groups = []
    return Score(
        value=50.0,
        label="insufficient_data",
        reasons=[],
        missing_groups=missing_groups,
        config_version=config_version,
    )


def combine(groups: dict[str, GroupResult]) -> Score:
    """Combine independent group signals; any failure returns a neutral score."""
    config_version = None
    try:
        if not isinstance(groups, Mapping):
            raise ValueError("Groups must be a mapping.")
        configuration, checksum = _load_scoring_config()
        config_version = configuration["version"]
        _persist_config_version(configuration, checksum)

        weights = configuration["weights"]
        bias = float(configuration["bias"])
        thresholds = configuration.get(
            "thresholds",
            {"credible": 70, "needs_verification": 40},
        )
        contributions: list[tuple[str, float, list[tuple[str, str]]]] = []
        missing_groups = set(weights)
        for group in sorted(groups):
            if not isinstance(group, str) or not group:
                raise ValueError("Group names must be non-empty strings.")
            phi, confidence, available, source_reasons = _validate_group_result(
                groups[group]
            )
            if group not in weights:
                missing_groups.add(group)
                continue
            if not available:
                continue
            missing_groups.discard(group)
            logit_contribution = float(weights[group]) * phi
            reasons = [_coerce_reason(reason, group) for reason in source_reasons]
            if not reasons:
                reasons = [(group, f"{group} evidence")]
            contributions.append((group, logit_contribution, reasons))

        if not contributions:
            return Score(
                value=50.0,
                label="insufficient_data",
                reasons=[],
                missing_groups=sorted(missing_groups),
                config_version=config_version,
            )

        total_logit = bias + sum(item[1] for item in contributions)
        value = min(100.0, max(0.0, 100.0 * _logistic(total_logit)))
        if value >= thresholds["credible"]:
            label = "credible"
        elif value >= thresholds["needs_verification"]:
            label = "needs_verification"
        else:
            label = "likely_false"

        reasons_out = []
        running_logit = bias
        for group, group_contribution, group_reasons in contributions:
            part = group_contribution / len(group_reasons)
            for code, message in group_reasons:
                next_logit = running_logit + part
                point_change = 100.0 * (
                    _logistic(next_logit) - _logistic(running_logit)
                )
                reasons_out.append(
                    Reason(
                        code=code,
                        message=message,
                        group=group,
                        contribution_points=point_change,
                        logit_contribution=part,
                    )
                )
                running_logit = next_logit
        reasons_out.sort(
            key=lambda reason: (
                -abs(reason.contribution_points),
                reason.group or "",
                reason.code,
                reason.message,
            )
        )
        return Score(
            value=value,
            label=label,
            reasons=reasons_out,
            missing_groups=sorted(missing_groups),
            config_version=config_version,
        )
    except Exception:
        logger.exception("Scoring failed; returning an insufficient-data score.")
        return _insufficient_data(groups, config_version)


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", normalized, flags=re.UNICODE).split())


def life_threat_override(transcript_or_text: Any) -> bool:
    """True means the caller must assign top priority regardless of the score."""
    try:
        if isinstance(transcript_or_text, str):
            text = transcript_or_text
        else:
            text = _get_field(
                transcript_or_text,
                "transcript",
                _get_field(transcript_or_text, "text", ""),
            )
        if not isinstance(text, str) or not text.strip():
            return False
        configuration = yaml.safe_load(LIFE_THREAT_CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(configuration, dict):
            return False
        if configuration.get("priority") != "top":
            return False
        phrases = configuration.get("phrases", [])
        if not isinstance(phrases, list):
            return False
        normalized_text = f" {_normalize_text(text)} "
        return any(
            isinstance(phrase, str)
            and phrase.strip()
            and f" {_normalize_text(phrase)} " in normalized_text
            for phrase in phrases
        )
    except Exception:
        logger.exception("Life-threat override evaluation failed.")
        return False
