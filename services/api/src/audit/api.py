from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from redis import Redis
from redis.exceptions import RedisError
import sqlalchemy as sa
from sqlalchemy.engine import Engine

from kibichi_api.realtime import _bearer_claims
from kibichi_api.reports import get_engine, get_redis_client

from .pack import AuditPackError, create_audit_pack

router = APIRouter()


@router.get("/v1/audit/{signal_id}/pack")
def download_audit_pack(
    signal_id: uuid.UUID,
    authorization: str | None = Header(default=None, alias="Authorization"),
    engine: Engine = Depends(get_engine),
    redis_client: Redis = Depends(get_redis_client),
):
    _bearer_claims(authorization)
    try:
        normalized_signal_id = str(signal_id)
        pack = create_audit_pack(engine, redis_client, normalized_signal_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except AuditPackError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (RedisError, sa.exc.SQLAlchemyError) as error:
        raise HTTPException(
            status_code=503,
            detail="Audit pack dependencies are unavailable.",
        ) from error

    return Response(
        content=pack,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="signal-{normalized_signal_id}-audit-pack.zip"'
            )
        },
    )
