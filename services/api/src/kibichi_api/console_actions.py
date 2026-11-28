from __future__ import annotations

import secrets
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from redis import Redis
import sqlalchemy as sa
from sqlalchemy.engine import Engine

from audit.chain import append_audit_record
from .models import decisions, devices, score_events, signals
from .realtime import _bearer_claims, publish_realtime_event
from .reports import get_engine, get_redis_client
from kibichi_observability import record_decision

router = APIRouter()

_QUESTION_POOL = {
    "en": (
        "What is the safest nearby landmark that responders can use to find you?",
        "What did you observe first, and what has changed since then?",
        "Is anyone in immediate danger or unable to move to safety?",
        "Can you describe the nearest entrance or access point?",
        "What should responders know before approaching the location?",
    ),
    "bg": (
        "Кой е най-безопасният близък ориентир, по който екипите могат да ви намерят?",
        "Какво забелязахте първо и какво се промени оттогава?",
        "Има ли човек в непосредствена опасност или който не може да стигне до безопасно място?",
        "Можете ли да опишете най-близкия вход или достъп до мястото?",
        "Какво трябва да знаят екипите, преди да се приближат?",
    ),
}


class DecisionSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["credible", "false", "request_callback", "escalate"]
    reason: str | None = Field(default=None, max_length=1000)


@router.get("/v1/signals/{signal_id}/question")
def get_verification_question(
    signal_id: str,
    locale: Literal["en", "bg"] = Query(default="en"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
) -> dict[str, str]:
    _bearer_claims(authorization)
    with engine.connect() as connection:
        exists = connection.scalar(
            sa.select(signals.c.signal_id).where(signals.c.signal_id == signal_id)
        )
    if exists is None:
        raise HTTPException(status_code=404, detail="Signal was not found.")
    pool = _QUESTION_POOL[locale]
    return {"question": secrets.choice(pool)}


@router.get("/v1/console/me")
def get_console_identity(
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, str]:
    claims = _bearer_claims(authorization)
    return {"subject": claims["sub"], "role": claims["role"]}


@router.post("/v1/signals/{signal_id}/decision", status_code=201)
def submit_decision(
    signal_id: str,
    submission: DecisionSubmission,
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
    redis_client: Redis = Depends(get_redis_client),
) -> dict[str, str]:
    claims = _bearer_claims(authorization)
    model_label: str | None = None
    with engine.begin() as connection:
        signal = connection.execute(
            sa.select(signals.c.signal_id, signals.c.device_id).where(
                signals.c.signal_id == signal_id
            )
        ).mappings().first()
        if signal is None:
            raise HTTPException(status_code=404, detail="Signal was not found.")

        model_label = connection.scalar(
            sa.select(score_events.c.label)
            .where(score_events.c.call_id == signal_id)
            .order_by(score_events.c.created_at.desc())
            .limit(1)
        )
        device_id = signal["device_id"]
        account_id = None
        if device_id:
            device = connection.execute(
                sa.select(devices.c.device_id, devices.c.account_id).where(
                    devices.c.device_id == device_id
                )
            ).mappings().first()
            if device is not None:
                device_id = device["device_id"]
                account_id = device["account_id"]
            else:
                device_id = None

        decision_id = str(uuid.uuid4())
        connection.execute(
            sa.insert(decisions).values(
                decision_id=decision_id,
                signal_id=signal_id,
                account_id=account_id,
                device_id=device_id,
                outcome=submission.outcome,
            )
        )
        payload = {
            "decision_id": decision_id,
            "outcome": submission.outcome,
            "reason": submission.reason,
            "role": claims["role"],
        }
        append_audit_record(
            connection,
            signal_id=signal_id,
            actor=claims["sub"],
            action="decision.made",
            payload=payload,
        )

    event = {
        "event": "decision.made",
        "signal_id": signal_id,
        "decision_id": decision_id,
        "outcome": submission.outcome,
        "reason": submission.reason,
    }
    record_decision(submission.outcome, model_label)
    publish_realtime_event(redis_client, "decision.made", event)
    return {"decision_id": decision_id, "outcome": submission.outcome, "status": "recorded"}
