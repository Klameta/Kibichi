from collections.abc import Mapping
from datetime import datetime, timezone
from functools import lru_cache
import logging
import math
import os
from typing import Any
from zoneinfo import ZoneInfo

import h3
import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.engine import Engine
import yaml

from ...models import place_profiles
from ..combiner import CONFIG_DIRECTORY, GroupResult, Reason

PLAUSIBILITY_CONFIG_PATH = CONFIG_DIRECTORY / "plausibility.yaml"
H3_RESOLUTION = 9
logger = logging.getLogger(__name__)


@lru_cache(maxsize=8)
def _engine_for_url(database_url: str) -> Engine:
    return sa.create_engine(database_url, pool_pre_ping=True)


def _neutral(code: str, message: str) -> GroupResult:
    return GroupResult(
        phi=0.0,
        confidence=0.0,
        available=False,
        reasons=[Reason(code=code, message=message, group="place")],
    )


def _coordinates(position: Any) -> tuple[float, float]:
    if isinstance(position, Mapping):
        latitude = position.get("latitude", position.get("lat"))
        longitude = position.get("longitude", position.get("lon", position.get("lng")))
    elif isinstance(position, (tuple, list)) and len(position) == 2:
        latitude, longitude = position
    else:
        latitude = getattr(position, "latitude", getattr(position, "lat", None))
        longitude = getattr(
            position,
            "longitude",
            getattr(position, "lon", getattr(position, "lng", None)),
        )
    latitude = float(latitude)
    longitude = float(longitude)
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise ValueError("Position coordinates are outside valid latitude/longitude ranges.")
    return latitude, longitude


def _load_profile(
    cell: str,
    connection: Connection | None,
    database_url: str | None,
) -> Mapping[str, Any] | None:
    statement = sa.select(place_profiles).where(place_profiles.c.h3_index == cell)
    if connection is not None:
        return connection.execute(statement).mappings().one_or_none()

    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        return None
    engine = _engine_for_url(url)
    with engine.connect() as active_connection:
        return active_connection.execute(statement).mappings().one_or_none()


def _load_config() -> dict[str, Any]:
    configuration = yaml.safe_load(PLAUSIBILITY_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(configuration, dict) or configuration.get("expert_prior") is not True:
        raise ValueError("Plausibility configuration must declare an expert prior.")
    if not isinstance(configuration.get("version"), str):
        raise ValueError("Plausibility configuration needs a version.")
    if not isinstance(configuration.get("incident_types"), dict):
        raise ValueError("Plausibility configuration needs incident types.")
    feature_weights = configuration.get("feature_weights")
    required_features = {
        "building_type",
        "land_use",
        "population_density",
        "time_of_day",
    }
    if not isinstance(feature_weights, dict) or set(feature_weights) != required_features:
        raise ValueError("Plausibility feature weights are incomplete.")
    if any(
        not isinstance(weight, (int, float))
        or isinstance(weight, bool)
        or not math.isfinite(weight)
        or weight <= 0
        for weight in feature_weights.values()
    ):
        raise ValueError("Plausibility feature weights must be positive finite numbers.")
    return configuration


def _category_counts(value: Any) -> dict[str, float]:
    if isinstance(value, Mapping):
        items = value.items()
    elif isinstance(value, list):
        items = ((category, 1) for category in value)
    else:
        raise ValueError("Place profile categories must be a mapping or list.")

    counts = {}
    for category, count in items:
        if (
            not isinstance(category, str)
            or not category
            or not isinstance(count, (int, float))
            or isinstance(count, bool)
            or not math.isfinite(count)
            or count < 0
        ):
            raise ValueError("Place profile category counts must be non-negative numbers.")
        if count:
            counts[category] = float(count)
    return counts


def _categorical_prior(
    counts: dict[str, float],
    priors: Mapping[str, Any],
    empty_category: str | None = None,
) -> tuple[float, str] | None:
    if not counts:
        if empty_category is None:
            return None
        category = empty_category
        value = priors.get(category, priors.get("default", 0.0))
        return float(value), category

    count_sum = sum(counts.values())
    value = sum(
        count * float(priors.get(category, priors.get("default", 0.0)))
        for category, count in counts.items()
    ) / count_sum
    label = ", ".join(sorted(counts))
    return value, label


def _population_band(density: float, bands: Mapping[str, Any]) -> str | None:
    for name, bounds in bands.items():
        if not isinstance(bounds, Mapping):
            raise ValueError("Population density bands must define numeric bounds.")
        minimum = bounds.get("min", 0)
        maximum = bounds.get("max")
        if density >= minimum and (maximum is None or density < maximum):
            return name
    return None


def _time_band(occurred_at: Any, configuration: Mapping[str, Any]) -> str:
    if occurred_at is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(occurred_at, datetime):
        moment = occurred_at
    elif isinstance(occurred_at, (int, float)) and not isinstance(occurred_at, bool):
        moment = datetime.fromtimestamp(occurred_at, tz=timezone.utc)
    elif isinstance(occurred_at, str):
        moment = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
    else:
        raise ValueError("Incident time must be a datetime, ISO timestamp, or Unix timestamp.")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)

    local_hour = moment.astimezone(ZoneInfo(configuration["timezone"])).hour
    for name, bounds in configuration["time_of_day_bands"].items():
        start, end = bounds["start"], bounds["end"]
        if (start <= end and start <= local_hour < end) or (
            start > end and (local_hour >= start or local_hour < end)
        ):
            return name
    raise ValueError("Incident time does not fit a configured time-of-day band.")


def extract_place(
    position: Any,
    incident_type: str,
    occurred_at: datetime | str | int | float | None = None,
    *,
    connection: Connection | None = None,
    database_url: str | None = None,
) -> GroupResult:
    """Return a neutral, evidence-bearing place group for an H3 resolution-9 cell."""
    try:
        latitude, longitude = _coordinates(position)
        cell = h3.latlng_to_cell(latitude, longitude, H3_RESOLUTION)
        profile = _load_profile(cell, connection, database_url)
        if profile is None:
            return _neutral("place_unknown", f"No place profile is available for H3 cell {cell}.")

        configuration = _load_config()
        incident_priors = configuration["incident_types"].get(incident_type)
        if not isinstance(incident_priors, dict):
            return _neutral(
                "incident_type_unknown",
                f"No plausibility prior is configured for incident type {incident_type}.",
            )

        building_priors = incident_priors["building_type"]
        building_counts = _category_counts(profile["building_types"])
        building = _categorical_prior(
            building_counts,
            building_priors,
            "none" if profile["osm_covered"] else None,
        )

        land_use = _categorical_prior(
            _category_counts(profile["land_use"]),
            incident_priors["land_use"],
        )

        observations: list[tuple[str, float, str]] = []
        if building is not None:
            observations.append(("building_type", building[0], building[1]))
        if land_use is not None:
            observations.append(("land_use", land_use[0], land_use[1]))

        density = profile["population_density"]
        if density is not None:
            if (
                not isinstance(density, (int, float))
                or isinstance(density, bool)
                or not math.isfinite(density)
                or density < 0
            ):
                raise ValueError("Population density must be a finite non-negative number.")
            band = _population_band(
                float(density),
                configuration["population_density_bands"],
            )
            if band is not None:
                observations.append(
                    (
                        "population_density",
                        float(incident_priors["population_density"].get(band, 0.0)),
                        band,
                    )
                )

        if not observations:
            return _neutral(
                "place_features_unknown",
                "The place profile has no usable plausibility features.",
            )

        time_band = _time_band(occurred_at, configuration)
        observations.append(
            (
                "time_of_day",
                float(incident_priors["time_of_day"].get(time_band, 0.0)),
                time_band,
            )
        )

        feature_weights = configuration["feature_weights"]
        denominator = sum(feature_weights[name] for name, _, _ in observations)
        if denominator <= 0:
            return _neutral(
                "place_features_unknown",
                "The place profile has no usable plausibility features.",
            )
        numerator = sum(
            feature_weights[name] * value for name, value, _ in observations
        )
        phi = max(-1.0, min(1.0, numerator / denominator))
        confidence = min(
            1.0,
            denominator / sum(feature_weights.values()),
        )
        reasons = [
            Reason(
                code=f"place.{feature}.{category.replace(' ', '_')}",
                message=f"{incident_type}: {feature} prior for {category} is {value:+.2f}.",
                group="place",
            )
            for feature, value, category in observations
        ]
        return GroupResult(
            phi=phi,
            confidence=confidence,
            available=True,
            reasons=reasons,
        )
    except Exception:
        logger.exception("Place plausibility extraction failed; returning neutral evidence.")
        return _neutral(
            "place_lookup_failed",
            "Place plausibility data was unavailable; no negative evidence was added.",
        )
