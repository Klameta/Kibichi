from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
import sqlalchemy as sa
from sqlalchemy.engine import Engine

from audit.chain import append_audit_record
from .models import config_versions
from .realtime import _bearer_claims
from .reports import get_engine
from .scoring.combiner import _load_scoring_config

router = APIRouter()


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    credible: int = Field(ge=1, le=100)
    needs_verification: int = Field(ge=0, le=99)

    @model_validator(mode="after")
    def ordered_thresholds(self):
        if self.needs_verification >= self.credible:
            raise ValueError("needs_verification must be lower than credible.")
        return self


class RetentionPeriods(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    signals_days: int = Field(ge=1, le=36500)
    transcripts_days: int = Field(ge=1, le=36500)
    audit_log_days: int = Field(ge=1, le=36500)


class ConfigSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    bias: float = Field(ge=-100, le=100)
    weights: dict[str, float] = Field(min_length=1)
    thresholds: Thresholds
    retention_periods: RetentionPeriods

    @field_validator("weights", mode="before")
    @classmethod
    def validate_weights(cls, value):
        if not isinstance(value, dict) or not value:
            raise ValueError("At least one scoring weight is required.")
        for name, weight in value.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or type(weight) not in (int, float)
                or not math.isfinite(weight)
                or not 0 <= weight <= 100
            ):
                raise ValueError("Weights must have non-empty names and finite values in [0, 100].")
        return value

    @field_validator("bias", mode="before")
    @classmethod
    def validate_bias(cls, value):
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 100:
            raise ValueError("Bias must be a finite number in [-100, 100].")
        return float(value)


def _require_admin(authorization: str | None) -> dict:
    claims = _bearer_claims(authorization)
    if claims["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access is required.")
    return claims


def _version_summary(row) -> dict:
    configuration = dict(row["configuration"])
    configuration.setdefault("thresholds", {"credible": 70, "needs_verification": 40})
    configuration.setdefault(
        "retention_periods",
        {"signals_days": 365, "transcripts_days": 90, "audit_log_days": 2555},
    )
    return {
        "version": row["version"],
        "configuration": configuration,
        "checksum": row["checksum"],
        "status": row["status"],
        "submitted_by": row["submitted_by"],
        "approved_by": row["approved_by"],
        "approved_at": row["approved_at"].isoformat() if row["approved_at"] else None,
        "previous_version": row["previous_version"],
        "evaluation_metrics": row["evaluation_metrics"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


def _active_configuration(connection) -> tuple[dict, str, dict | None]:
    row = connection.execute(
        sa.select(config_versions)
        .where(
            config_versions.c.config_name == "scoring",
            config_versions.c.status == "active",
            config_versions.c.submitted_by.is_not(None),
        )
        .order_by(config_versions.c.approved_at.desc())
        .limit(1)
    ).mappings().first()
    if row is not None:
        return row["configuration"], row["version"], row["evaluation_metrics"]
    configuration, checksum = _load_scoring_config()
    version = configuration["version"]
    stored = connection.execute(
        sa.select(config_versions.c.checksum).where(
            config_versions.c.config_name == "scoring",
            config_versions.c.version == version,
        )
    ).scalar_one_or_none()
    if stored is not None and stored != checksum:
        raise ValueError("The scoring version is already recorded with different contents.")
    if stored is None:
        connection.execute(
            sa.insert(config_versions).values(
                config_name="scoring",
                version=version,
                checksum=checksum,
                configuration=configuration,
                status="active",
            )
        )
    connection.execute(
        sa.update(config_versions)
        .where(
            config_versions.c.config_name == "scoring",
            config_versions.c.status == "active",
            config_versions.c.submitted_by.is_(None),
            config_versions.c.version != version,
        )
        .values(status="superseded")
    )
    return configuration, version, None


@router.get("/v1/admin/config")
def get_admin_config(
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
) -> dict:
    _require_admin(authorization)
    with engine.begin() as connection:
        active_configuration, active_version, active_metrics = _active_configuration(connection)
        history = list(connection.execute(
            sa.select(config_versions)
            .where(config_versions.c.config_name == "scoring")
            .order_by(config_versions.c.created_at.desc())
        ).mappings())
        last_metrics_row = connection.execute(
            sa.select(
                config_versions.c.evaluation_metrics,
                config_versions.c.created_at,
            )
            .where(
                config_versions.c.config_name == "scoring",
                config_versions.c.evaluation_metrics.is_not(None),
            )
            .order_by(config_versions.c.created_at.desc())
            .limit(1)
        ).mappings().first()
        pending = [
            _version_summary(row)
            for row in history
            if row["status"] == "pending_approval"
        ]
        return {
            "active": {
                "version": active_version,
                "configuration": active_configuration,
                "evaluation_metrics": active_metrics,
            },
            "pending": pending,
            "history": [_version_summary(row) for row in history],
            "last_evaluation_metrics": (
                {
                    "metrics": last_metrics_row["evaluation_metrics"],
                    "created_at": last_metrics_row["created_at"].isoformat(),
                }
                if last_metrics_row
                else None
            ),
        }


@router.put("/v1/admin/config", status_code=202)
def submit_admin_config(
    submission: ConfigSubmission,
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
) -> dict:
    claims = _require_admin(authorization)
    with engine.begin() as connection:
        pending_version = connection.scalar(
            sa.select(config_versions.c.version).where(
                config_versions.c.config_name == "scoring",
                config_versions.c.status == "pending_approval",
            )
        )
        if pending_version is not None:
            raise HTTPException(
                status_code=409,
                detail="A scoring configuration is already awaiting approval.",
            )

        current, previous_version, _ = _active_configuration(connection)
        version = f"admin-{uuid.uuid4().hex}"
        configuration = {
            "version": version,
            "bias": submission.bias,
            "weights": submission.weights,
            "thresholds": submission.thresholds.model_dump(),
            "retention_periods": submission.retention_periods.model_dump(),
        }
        checksum = hashlib.sha256(
            json.dumps(
                configuration,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        latest_metrics = connection.execute(
            sa.select(config_versions.c.evaluation_metrics)
            .where(
                config_versions.c.config_name == "scoring",
                config_versions.c.evaluation_metrics.is_not(None),
            )
            .order_by(config_versions.c.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        try:
            connection.execute(
                sa.insert(config_versions).values(
                    config_name="scoring",
                    version=version,
                    checksum=checksum,
                    configuration=configuration,
                    status="pending_approval",
                    submitted_by=claims["sub"],
                    previous_version=previous_version,
                    evaluation_metrics=latest_metrics,
                )
            )
        except sa.exc.IntegrityError as error:
            raise HTTPException(
                status_code=409,
                detail="A scoring configuration is already awaiting approval.",
            ) from error
        append_audit_record(
            connection,
            signal_id=None,
            actor=claims["sub"],
            action="config.submitted",
            payload={
                "version": version,
                "previous_version": previous_version,
                "checksum": checksum,
                "status": "pending_approval",
            },
        )

    return {
        "version": version,
        "previous_version": previous_version,
        "status": "pending_approval",
        "configuration": configuration,
        "evaluation_metrics": latest_metrics,
        "submitted_by": claims["sub"],
    }


@router.post("/v1/admin/config/{version}/approve")
def approve_admin_config(
    version: str,
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
) -> dict[str, str]:
    claims = _require_admin(authorization)
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        pending = connection.execute(
            sa.select(config_versions.c.submitted_by).where(
                config_versions.c.config_name == "scoring",
                config_versions.c.version == version,
                config_versions.c.status == "pending_approval",
            )
        ).first()
        if pending is None:
            raise HTTPException(status_code=404, detail="Pending configuration was not found.")
        if pending.submitted_by == claims["sub"]:
            raise HTTPException(
                status_code=403,
                detail="A different admin must approve this configuration.",
            )

        connection.execute(
            sa.update(config_versions)
            .where(
                config_versions.c.config_name == "scoring",
                config_versions.c.status == "active",
            )
            .values(status="superseded")
        )
        result = connection.execute(
            sa.update(config_versions)
            .where(
                config_versions.c.config_name == "scoring",
                config_versions.c.version == version,
                config_versions.c.status == "pending_approval",
            )
            .values(
                status="active",
                approved_by=claims["sub"],
                approved_at=now,
            )
        )
        if result.rowcount != 1:
            raise HTTPException(status_code=409, detail="Configuration approval conflicted.")
        append_audit_record(
            connection,
            signal_id=None,
            actor=claims["sub"],
            action="config.activated",
            payload={
                "version": version,
                "approved_by": claims["sub"],
                "submitted_by": pending.submitted_by,
            },
        )
    return {"version": version, "status": "active", "approved_by": claims["sub"]}
