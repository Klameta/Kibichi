#!/usr/bin/env python3
"""Import OpenStreetMap buildings/land use and population density into H3-9 cells."""

import argparse
import csv
import json
import math
import os
import sys
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import h3
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

from kibichi_api.models import place_profiles

H3_RESOLUTION = 9
MAX_REGION_CELLS = 250_000
DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def parse_bbox(value):
    try:
        south, west, north, east = (float(part.strip()) for part in value.split(","))
    except (TypeError, ValueError) as error:
        raise ValueError("BBox must be south,west,north,east.") from error
    if (
        not all(math.isfinite(coord) for coord in (south, west, north, east))
        or not -90 <= south < north <= 90
        or not -180 <= west < east <= 180
    ):
        raise ValueError("BBox coordinates must be finite and within geographic bounds.")
    return south, west, north, east


def _bbox_cell_count(bbox):
    south, west, north, east = bbox
    height_km = (north - south) * 111.32
    width_km = (east - west) * 111.32 * math.cos(math.radians((south + north) / 2))
    approximate_cells = height_km * width_km / 0.105
    if approximate_cells > MAX_REGION_CELLS:
        raise ValueError(
            f"Region is too large for one import (about {approximate_cells:.0f} H3 cells)."
        )


def _h3_cells_for_bbox(bbox):
    _bbox_cell_count(bbox)
    south, west, north, east = bbox
    polygon = {
        "type": "Polygon",
        "coordinates": [
            [
                [west, south],
                [east, south],
                [east, north],
                [west, north],
                [west, south],
            ]
        ],
    }
    return h3.geo_to_cells(polygon, H3_RESOLUTION)


def _inside_bbox(latitude, longitude, bbox):
    south, west, north, east = bbox
    return south <= latitude <= north and west <= longitude <= east


def _empty_profile(cell):
    return {
        "h3_index": cell,
        "building_types": {},
        "land_use": {},
        "osm_names": [],
        "population_density": None,
        "population_samples": 0,
        "osm_feature_count": 0,
        "osm_covered": True,
    }


def _increment(counts, value):
    category = value.strip().casefold()
    if category in {"", "no", "false", "none"}:
        return
    if category in {"yes", "true"}:
        category = "other"
    counts[category] = counts.get(category, 0) + 1


def _osm_names(tags):
    names = set()
    for key in ("name", "name:bg", "name:en", "official_name", "int_name", "loc_name"):
        value = tags.get(key)
        if isinstance(value, str):
            names.update(part.strip() for part in value.split(";") if part.strip())
    return names


def _read_population_grid(path, bbox):
    density_samples = {}
    with open(path, newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        required = {"latitude", "longitude", "population_density"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(
                "Population CSV must have latitude,longitude,population_density columns."
            )
        for line_number, row in enumerate(reader, start=2):
            try:
                latitude = float(row["latitude"])
                longitude = float(row["longitude"])
                density = float(row["population_density"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"Invalid population-grid row {line_number}.") from error
            if (
                not all(math.isfinite(value) for value in (latitude, longitude, density))
                or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180
                or density < 0
            ):
                raise ValueError(f"Invalid population-grid value on row {line_number}.")
            if not _inside_bbox(latitude, longitude, bbox):
                raise ValueError(f"Population-grid row {line_number} is outside the bbox.")
            cell = h3.latlng_to_cell(latitude, longitude, H3_RESOLUTION)
            density_samples.setdefault(cell, []).append(density)
    return density_samples


def build_profiles(bbox, elements, population_csv=None):
    """Aggregate Overpass elements and grid centroids to H3-9 place profiles."""
    profiles = {
        cell: _empty_profile(cell)
        for cell in _h3_cells_for_bbox(bbox)
    }
    seen_elements = set()
    for element in elements:
        element_id = (element.get("type"), element.get("id"))
        if element_id in seen_elements:
            continue
        seen_elements.add(element_id)
        tags = element.get("tags", {})
        center = element.get("center", element)
        latitude, longitude = center.get("lat"), center.get("lon")
        if latitude is None or longitude is None:
            continue
        latitude, longitude = float(latitude), float(longitude)
        if not _inside_bbox(latitude, longitude, bbox):
            continue
        building = tags.get("building")
        land_use = tags.get("landuse")
        names = _osm_names(tags)
        if not building and not land_use and not names:
            continue

        cell = h3.latlng_to_cell(latitude, longitude, H3_RESOLUTION)
        profile = profiles.setdefault(cell, _empty_profile(cell))
        if building:
            _increment(profile["building_types"], building)
        if land_use:
            _increment(profile["land_use"], land_use)
        profile["osm_names"] = sorted(set(profile["osm_names"]) | names)
        profile["osm_feature_count"] += 1

    if population_csv:
        for cell, samples in _read_population_grid(population_csv, bbox).items():
            profile = profiles.setdefault(cell, _empty_profile(cell))
            profile["population_samples"] = len(samples)
            profile["population_density"] = sum(samples) / len(samples)

    return [profiles[cell] for cell in sorted(profiles)]


def fetch_osm_elements(bbox, endpoint=DEFAULT_OVERPASS_URL, timeout=120):
    south, west, north, east = bbox
    bbox_text = f"{south},{west},{north},{east}"
    query = f"""
[out:json][timeout:90];
(
  way["building"]({bbox_text});
  relation["building"]({bbox_text});
  way["landuse"]({bbox_text});
  relation["landuse"]({bbox_text});
  node["name"]["place"]({bbox_text});
  node["name"]["amenity"]({bbox_text});
  node["name"]["shop"]({bbox_text});
  node["name"]["public_transport"]({bbox_text});
  node["name"]["tourism"]({bbox_text});
  way["name"]["amenity"]({bbox_text});
  way["name"]["shop"]({bbox_text});
  way["name"]["highway"]({bbox_text});
  way["name"]["public_transport"]({bbox_text});
  way["name"]["tourism"]({bbox_text});
  relation["name"]["amenity"]({bbox_text});
  relation["name"]["shop"]({bbox_text});
  relation["name"]["highway"]({bbox_text});
  relation["name"]["public_transport"]({bbox_text});
  relation["name"]["tourism"]({bbox_text});
);
out center tags;
"""
    request = Request(
        endpoint,
        data=urlencode({"data": query}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "KibichiPlaceIngest/0.1 (OpenStreetMap data import)",
        },
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    elements = result.get("elements")
    if not isinstance(elements, list):
        raise ValueError("Overpass response does not contain an elements array.")
    return elements


def upsert_profiles(engine, profiles):
    if not sa.inspect(engine).has_table(place_profiles.name):
        raise ValueError("place_profiles table is missing; apply API migrations first.")
    if not profiles:
        return 0

    dialect = engine.dialect.name
    if dialect == "postgresql":
        insert = postgresql.insert
    elif dialect == "sqlite":
        insert = sqlite.insert
    else:
        raise ValueError(f"Unsupported database dialect for place import: {dialect}.")

    update_columns = (
        "building_types",
        "land_use",
        "osm_names",
        "population_density",
        "population_samples",
        "osm_feature_count",
        "osm_covered",
    )
    with engine.begin() as connection:
        for start in range(0, len(profiles), 1000):
            batch = profiles[start : start + 1000]
            statement = insert(place_profiles).values(batch)
            statement = statement.on_conflict_do_update(
                index_elements=[place_profiles.c.h3_index],
                set_={
                    column: getattr(statement.excluded, column)
                    for column in update_columns
                }
                | {"updated_at": sa.func.now()},
            )
            connection.execute(statement)
    return len(profiles)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Import OSM place context and a population grid into H3 resolution 9."
    )
    parser.add_argument(
        "--bbox",
        required=True,
        help="Region bounds as south,west,north,east in decimal degrees.",
    )
    parser.add_argument(
        "--population-csv",
        required=True,
        help="CSV with latitude,longitude,population_density (people/km²).",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="SQLAlchemy URL; defaults to DATABASE_URL.",
    )
    parser.add_argument("--overpass-url", default=DEFAULT_OVERPASS_URL)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if not args.database_url:
            raise ValueError("Pass --database-url or set DATABASE_URL.")
        bbox = parse_bbox(args.bbox)
        elements = fetch_osm_elements(bbox, endpoint=args.overpass_url)
        profiles = build_profiles(bbox, elements, args.population_csv)
        engine = sa.create_engine(args.database_url, pool_pre_ping=True)
        try:
            count = upsert_profiles(engine, profiles)
        finally:
            engine.dispose()
    except (OSError, URLError, ValueError, SQLAlchemyError) as error:
        print(f"ingest_places: {error}", file=sys.stderr)
        return 2
    print(f"Imported {count} place profiles at H3 resolution {H3_RESOLUTION}.")
    print("Data attribution: © OpenStreetMap contributors (ODbL).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
