# Kibichi

Kibichi is an emergency-reporting prototype with a React console, an Expo mobile app, a FastAPI service, and voice and geospatial workers; it is **advisory only**—scores and flags may support human review, but must never suppress or drop a signal.

## Architecture

The requested architecture plan is [docs/plan.md](docs/plan.md). **TODO(confirm):** that file is not present in this checkout; [docs/README.md](docs/README.md) and the service documentation describe the current repository instead.

The main components are `apps/console`, `apps/mobile`, `services/api`, `services/voice_worker`, `services/geo_worker`, shared packages under `packages/`, and synthetic-data tooling under `tools/synth`. The API persists data in PostgreSQL/PostGIS; Redis and MinIO support the local Compose stack. Caddy serves the console and proxies API routes.

## Quick start

Run these three steps from an empty directory:

1. Clone the repository:

   ```sh
   git clone https://github.com/Klameta/Kibichi.git .
   ```

2. From the repository root, provision the Oracle Cloud VM and wait for its application URL:

   ```sh
   ./start.bash
   ```

3. Open the HTTPS application URL printed by the script in your browser.

The deployment script needs an OCI profile and asks for values it cannot infer. For a local-only run without Oracle Cloud, use the alternative below.

### Local-only alternative

From the repository root, run:

```sh
docker compose up --build
```

Compose has local-development fallback values, including an internal Caddy certificate. Do not use those fallback credentials outside local development.

## Demo data and accounts

The Compose `init` service applies migrations and inserts three synthetic scaffold records once per database volume. They are data records, **not login accounts**. There is no provisioned application demo account or connected phone-authentication service; the mobile UI accepts the fixed demo OTP `123456`, which is not authentication. `make seed` is intentionally a no-op.

The optional generator creates fictional calls, reports, locations, and accounts. Its audio option uses generic Piper TTS voices; it does not use real callers or clone real people. See [tools/synth/README.md](tools/synth/README.md) for generation details.

## Tests and development

Run the repository test suite with:

```sh
make test
```

With the Compose stack running, run the synthetic red-team checks with:

```sh
make redteam
```

With the stack running and k6 installed, run the load scenario with:

```sh
make load
```

`make lint`, `make build`, and `make infra-check` provide additional checks. See [docs/README.md](docs/README.md), [docs/load-testing.md](docs/load-testing.md), and [docs/infrastructure.md](docs/infrastructure.md).

## License and AI use

**License:** TODO(confirm). No `LICENSE` file is present in this checkout, so no license is claimed here.

**AI use:** the synthetic-data tooling can generate generic Piper TTS audio and explicitly labels generated examples as synthetic. No repository-wide policy for use of AI-generated code or production AI decisions is documented (TODO(confirm)); scoring is advisory and must not drop a signal.
