from datetime import datetime, timezone

import h3
import sqlalchemy as sa

from kibichi_api.models import place_profiles
from kibichi_api.scoring.extractors.place import extract_place

SOFIA_POSITION = {"latitude": 42.6977, "longitude": 23.3219}
INCIDENT_TIME = datetime(2026, 6, 1, 10, tzinfo=timezone.utc)


def _insert_profile(connection, position, **values):
    cell = h3.latlng_to_cell(
        position["latitude"],
        position["longitude"],
        9,
    )
    profile = {
        "h3_index": cell,
        "building_types": {},
        "land_use": {},
        "population_density": None,
        "population_samples": 0,
        "osm_feature_count": 0,
        "osm_covered": True,
    }
    profile.update(values)
    connection.execute(sa.insert(place_profiles).values(**profile))
    return cell


def test_factory_fire_in_known_empty_field_is_negative():
    engine = sa.create_engine("sqlite://")
    place_profiles.create(engine)
    with engine.begin() as connection:
        _insert_profile(
            connection,
            SOFIA_POSITION,
            population_density=0,
        )

    with engine.connect() as connection:
        result = extract_place(
            SOFIA_POSITION,
            "factory_fire",
            INCIDENT_TIME,
            connection=connection,
        )

    assert result.available is True
    assert result.phi < 0
    assert any(reason.code == "place.building_type.none" for reason in result.reasons)
    engine.dispose()


def test_apartment_fire_in_residential_block_is_positive():
    engine = sa.create_engine("sqlite://")
    place_profiles.create(engine)
    with engine.begin() as connection:
        _insert_profile(
            connection,
            SOFIA_POSITION,
            building_types={"apartments": 8},
            land_use={"residential": 1},
            population_density=2400,
            population_samples=1,
            osm_feature_count=9,
        )

    with engine.connect() as connection:
        result = extract_place(
            SOFIA_POSITION,
            "apartment_fire",
            INCIDENT_TIME,
            connection=connection,
        )

    assert result.available is True
    assert result.phi > 0
    assert any(reason.code == "place.building_type.apartments" for reason in result.reasons)
    engine.dispose()


def test_unknown_place_is_neutral_and_unavailable():
    engine = sa.create_engine("sqlite://")
    place_profiles.create(engine)

    with engine.connect() as connection:
        result = extract_place(
            {"latitude": 41.0, "longitude": 24.0},
            "factory_fire",
            INCIDENT_TIME,
            connection=connection,
        )

    assert result.phi == 0
    assert result.confidence == 0
    assert result.available is False
    assert result.reasons[0].code == "place_unknown"
    engine.dispose()
