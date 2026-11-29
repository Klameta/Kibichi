# Repository layout

- `apps/console` — React, TypeScript, and Vite web application.
- `apps/mobile` — Expo React Native application.
- `services/api` — FastAPI service.
- `services/voice_worker` — Redis-stream audio worker for VAD, ASR transcription, and anti-spoof processing; see [voice-worker.md](voice-worker.md).
- `services/geo_worker` — Python health/metrics worker scaffold; geospatial plausibility scoring currently runs in the API.
- `services/postgres` — PostgreSQL 16 image with PostGIS and pgvector extensions.
- `packages/ui`, `packages/api-client`, and `packages/i18n` — shared TypeScript workspaces.
- `openapi/openapi.yaml` — API contract.
- `config` — scoring, life-threat, and place-plausibility priors.
- `tools/synth` — synthetic-data generator.
- `tools/ingest_places.py` — OSM and population-grid H3 importer.
- `tests` — top-level test entry-point documentation.

## Local stack

The default Compose stack exposes only Caddy on host ports 80, 443, and 8080. Services communicate over an internal network; their persistent data uses named volumes. The optional monitoring profile adds Prometheus, Grafana, and Loki:

```sh
docker compose --profile monitoring up --build
```

After starting the stack, wait for every enabled service healthcheck and call `GET /healthz` through Caddy with:

```sh
python scripts/wait_for_stack.py
```

For the optional profile, pass the same profile to the checker: `python scripts/wait_for_stack.py --profile monitoring`.

The init job applies Alembic migrations on each start and inserts its synthetic demo rows only once per persistent database volume. Resource ceilings are documented next to each Compose memory and CPU limit; the combined limits remain below 16 GiB, including monitoring.

## Place profiles and plausibility

Install the API package, apply its migrations, then import a region using a south,west,north,east bounding box and a population grid CSV:

```sh
python -m pip install -e services/api
python -m alembic -c services/api/alembic.ini upgrade head
python tools/ingest_places.py --bbox 42.65,23.25,42.75,23.40 --population-csv population.csv
```

Set `DATABASE_URL` to the target database before running the migration and importer. The importer reads building and land-use ways/relations from OpenStreetMap's Overpass API and aggregates them into H3 resolution-9 cells. The CSV must contain `latitude`, `longitude`, and `population_density` columns; density is people per square kilometre. The ingest output and this repository's OSM-derived data require attribution to © OpenStreetMap contributors and are subject to the ODbL.

`config/plausibility.yaml` is an **uncalibrated expert prior**, not a measured probability. Its incident/building/land-use/population/time-of-day values are weighted into `phi`; recalibrate and version it with representative, locally validated data before operational use. An imported empty H3 cell is explicit no-building evidence; a cell without a profile is unavailable and contributes neutral evidence. A low plausibility score must never be used by itself to dismiss an emergency report.
