import csv

import h3
import sqlalchemy as sa

from kibichi_api.models import place_profiles
from tools.ingest_places import build_profiles, parse_bbox, upsert_profiles


def test_ingestion_aggregates_osm_and_population_into_resolution_nine(tmp_path):
    bbox = parse_bbox("42.69,23.31,42.71,23.33")
    population_path = tmp_path / "population.csv"
    with population_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=("latitude", "longitude", "population_density"),
        )
        writer.writeheader()
        writer.writerows(
            (
                {
                    "latitude": "42.69770",
                    "longitude": "23.32190",
                    "population_density": "1200",
                },
                {
                    "latitude": "42.69771",
                    "longitude": "23.32191",
                    "population_density": "800",
                },
            )
        )
    elements = [
        {
            "type": "way",
            "id": 101,
            "center": {"lat": 42.6977, "lon": 23.3219},
            "tags": {
                "building": "apartments",
                "landuse": "residential",
                "name": "Дом на площада",
                "name:en": "Square House",
            },
        },
        {
            "type": "node",
            "id": 102,
            "lat": 42.69771,
            "lon": 23.32191,
            "tags": {"name": "Local Clinic", "amenity": "clinic"},
        },
    ]

    profiles = build_profiles(bbox, elements, population_path)
    cell = h3.latlng_to_cell(42.6977, 23.3219, 9)
    populated = next(profile for profile in profiles if profile["h3_index"] == cell)

    assert len(profiles) > 1
    assert all(h3.get_resolution(profile["h3_index"]) == 9 for profile in profiles)
    assert populated["building_types"] == {"apartments": 1}
    assert populated["land_use"] == {"residential": 1}
    assert populated["osm_names"] == ["Local Clinic", "Square House", "Дом на площада"]
    assert populated["population_density"] == 1000
    assert populated["population_samples"] == 2
    assert any(profile["osm_feature_count"] == 0 for profile in profiles)

    engine = sa.create_engine("sqlite://")
    place_profiles.create(engine)
    assert upsert_profiles(engine, profiles) == len(profiles)
    with engine.connect() as connection:
        assert connection.scalar(
            sa.select(sa.func.count()).select_from(place_profiles)
        ) == len(profiles)
    engine.dispose()
