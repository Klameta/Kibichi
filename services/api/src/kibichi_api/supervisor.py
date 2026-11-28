from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import unicodedata
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query
import sqlalchemy as sa
from sqlalchemy.engine import Engine

from .models import signals
from .realtime import _bearer_claims
from .reports import get_engine

router = APIRouter()
LOW_TRUST_FLAGS = frozenset({"bad_signature", "rate_limited", "low_trust", "unverified"})
MAX_SIGNALS = 500
CLUSTER_RADIUS_METERS = 2_000
CLUSTER_WINDOW = timedelta(minutes=30)
SCRIPT_TOKEN_SIMILARITY_THRESHOLD = 0.80
SCRIPT_PHRASE_SIMILARITY_THRESHOLD = 0.70


def _coordinates(value):
    if isinstance(value, dict):
        nested = value.get("position", value.get("coordinates", value.get("location")))
        if nested is not None and nested is not value:
            found = _coordinates(nested)
            if found:
                return found
        lat = value.get("latitude", value.get("lat"))
        lon = value.get("longitude", value.get("lon", value.get("lng")))
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        lat, lon = value[0], value[1]
    else:
        return None
    try:
        latitude, longitude = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return {"latitude": latitude, "longitude": longitude}


def _payload_details(payload):
    if not isinstance(payload, dict):
        return "unknown", None, ""
    report = payload.get("report")
    nested = report if isinstance(report, dict) else {}
    category = next(
        (
            value.strip()
            for value in (
                payload.get("category"),
                payload.get("incident_type"),
                nested.get("category"),
                nested.get("incident_type"),
            )
            if isinstance(value, str) and value.strip()
        ),
        "unknown",
    )
    location = next(
        (
            found
            for found in (
                _coordinates(payload.get("position")),
                _coordinates(payload.get("location")),
                _coordinates(payload.get("aml_position")),
                _coordinates(nested.get("position")),
                _coordinates(nested.get("location")),
            )
            if found
        ),
        None,
    )
    text = next(
        (
            value.strip()
            for value in (
                payload.get("transcript"),
                payload.get("description"),
                payload.get("text"),
                nested.get("transcript"),
                nested.get("description"),
                nested.get("text"),
            )
            if isinstance(value, str) and len(value.strip()) >= 24
        ),
        "",
    )
    return category, location, text[:2000]


def _is_low_trust(flags) -> bool:
    if isinstance(flags, dict):
        return any(bool(value) and key in LOW_TRUST_FLAGS for key, value in flags.items())
    return isinstance(flags, (list, tuple, set)) and any(
        str(flag) in LOW_TRUST_FLAGS for flag in flags
    )


def _utc(value) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _distance_meters(first, second) -> float:
    from math import atan2, cos, radians, sin, sqrt

    lat1, lat2 = radians(first["latitude"]), radians(second["latitude"])
    delta_lat = lat2 - lat1
    delta_lon = radians(second["longitude"] - first["longitude"])
    value = sin(delta_lat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    return 6_371_008.8 * 2 * atan2(sqrt(value), sqrt(1 - value))


def _normalize_script(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", value, flags=re.UNICODE).split())


def _script_signatures(value: str):
    tokens = value.split()
    if len(tokens) < 5:
        return None
    phrases = {
        " ".join(tokens[index : index + 3])
        for index in range(len(tokens) - 2)
    }
    return set(tokens), phrases


def _jaccard_similarity(first: set[str], second: set[str]) -> float:
    union = first | second
    return len(first & second) / len(union) if union else 0.0


def _hourly_rates(records, now: datetime, hours: int) -> list[dict]:
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    buckets = {
        current_hour - timedelta(hours=offset): {"total": 0, "low_trust": 0}
        for offset in range(hours - 1, -1, -1)
    }
    for record in records:
        hour = _utc(record["received_at"]).replace(minute=0, second=0, microsecond=0)
        bucket = buckets.get(hour)
        if bucket is None:
            continue
        bucket["total"] += 1
        if record["low_trust"]:
            bucket["low_trust"] += 1
    return [
        {
            "hour": hour.isoformat(),
            "total": counts["total"],
            "low_trust": counts["low_trust"],
            "rate": counts["low_trust"] / counts["total"] if counts["total"] else 0.0,
        }
        for hour, counts in buckets.items()
    ]


def _correlated_clusters(records) -> list[dict]:
    clusters = []
    for record in sorted(records, key=lambda row: row["received_at"]):
        position = record["position"]
        if position is None:
            continue
        event_time = _utc(record["received_at"])
        match = next(
            (
                cluster
                for cluster in clusters
                if cluster["incident_type"].casefold() == record["incident_type"].casefold()
                and abs(event_time - cluster["last_seen"]) <= CLUSTER_WINDOW
                and _distance_meters(position, cluster["centroid"]) <= CLUSTER_RADIUS_METERS
            ),
            None,
        )
        if match is None:
            clusters.append(
                {
                    "cluster_id": str(uuid.uuid4()),
                    "incident_type": record["incident_type"],
                    "centroid": position.copy(),
                    "positions": [position],
                    "signals": [record],
                    "first_seen": event_time,
                    "last_seen": event_time,
                }
            )
            continue
        match["signals"].append(record)
        match["positions"].append(position)
        match["last_seen"] = event_time
        match["centroid"] = {
            "latitude": sum(point["latitude"] for point in match["positions"]) / len(match["positions"]),
            "longitude": sum(point["longitude"] for point in match["positions"]) / len(match["positions"]),
        }

    result = []
    for cluster in clusters:
        if len(cluster["signals"]) < 2:
            continue
        result.append(
            {
                "cluster_id": cluster["cluster_id"],
                "incident_type": cluster["incident_type"],
                "count": len(cluster["signals"]),
                "low_trust_count": sum(signal["low_trust"] for signal in cluster["signals"]),
                "centroid": cluster["centroid"],
                "first_seen": cluster["first_seen"].isoformat(),
                "last_seen": cluster["last_seen"].isoformat(),
                "signals": [
                    {
                        "signal_id": signal["signal_id"],
                        "received_at": _utc(signal["received_at"]).isoformat(),
                        "low_trust": signal["low_trust"],
                        "text": signal["text"][:280],
                        "position": signal["position"],
                    }
                    for signal in cluster["signals"]
                ],
            }
        )
    return sorted(result, key=lambda cluster: (-cluster["count"], cluster["first_seen"]))


def _same_script_groups(records) -> list[dict]:
    candidates = [
        (record, _script_signatures(_normalize_script(record["text"])))
        for record in records
        if record["text"]
    ]
    candidates = [(record, signatures) for record, signatures in candidates if signatures]
    parents = list(range(len(candidates)))

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for left in range(len(candidates)):
        signature_left = candidates[left][1]
        for right in range(left + 1, len(candidates)):
            signature_right = candidates[right][1]
            token_similarity = _jaccard_similarity(
                signature_left[0],
                signature_right[0],
            )
            phrase_similarity = _jaccard_similarity(
                signature_left[1],
                signature_right[1],
            )
            if (
                token_similarity >= SCRIPT_TOKEN_SIMILARITY_THRESHOLD
                or phrase_similarity >= SCRIPT_PHRASE_SIMILARITY_THRESHOLD
            ):
                parents[find(right)] = find(left)

    groups = {}
    for index, (record, _) in enumerate(candidates):
        groups.setdefault(find(index), []).append(record)
    result = []
    for values in groups.values():
        if len(values) < 2:
            continue
        result.append(
            {
                "candidate_id": str(uuid.uuid4()),
                "signal_ids": [record["signal_id"] for record in values],
                "count": len(values),
                "sample": values[0]["text"][:280],
                "similarity_rule": "token overlap >= 0.80 or 3-word phrase overlap >= 0.70",
                "first_seen": min(_utc(record["received_at"]) for record in values).isoformat(),
                "last_seen": max(_utc(record["received_at"]) for record in values).isoformat(),
            }
        )
    return sorted(result, key=lambda group: (-group["count"], group["first_seen"]))


@router.get("/v1/supervisor/overview")
def get_supervisor_overview(
    authorization: str | None = Header(default=None, alias="Authorization"),
    window_hours: int = Query(default=24, ge=1, le=168),
    engine: Engine = Depends(get_engine),
) -> dict:
    claims = _bearer_claims(authorization)
    if claims["role"] not in {"supervisor", "admin"}:
        raise HTTPException(status_code=403, detail="Supervisor access is required.")

    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    with engine.connect() as connection:
        hourly_rows = connection.execute(
            sa.select(signals.c.received_at, signals.c.flags)
            .where(signals.c.received_at >= since)
            .order_by(signals.c.received_at.desc())
        ).mappings()
        hourly_records = [
            {
                "received_at": row["received_at"],
                "low_trust": _is_low_trust(row["flags"]),
            }
            for row in hourly_rows
        ]
        rows = connection.execute(
            sa.select(
                signals.c.signal_id,
                signals.c.received_at,
                signals.c.payload,
                signals.c.flags,
            )
            .where(signals.c.received_at >= since)
            .order_by(signals.c.received_at.desc())
            .limit(MAX_SIGNALS)
        ).mappings()
        records = []
        for row in rows:
            incident_type, position, text = _payload_details(row["payload"])
            records.append(
                {
                    "signal_id": row["signal_id"],
                    "received_at": row["received_at"],
                    "incident_type": incident_type,
                    "position": position,
                    "text": text,
                    "low_trust": _is_low_trust(row["flags"]),
                }
            )

    return {
        "window_hours": window_hours,
        "generated_at": now.isoformat(),
        "clusters": _correlated_clusters(records),
        "correlation_sample_count": len(records),
        "correlation_sampled": len(hourly_records) > len(records),
        "hourly_low_trust": _hourly_rates(hourly_records, now, window_hours),
        "same_script_candidates": _same_script_groups(records),
    }
