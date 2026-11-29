# Kibichi

Kibichi is an emergency-reporting prototype with a React console, an Expo mobile app, a FastAPI service, and voice and geospatial workers; it is **advisory only**—scores and flags may support human review, but must never suppress or drop a signal.

## Architecture

The requested architecture plan is [docs/plan.md](docs/plan.md). **TODO(confirm):** that file is not present in this checkout; [docs/README.md](docs/README.md) and the service documentation describe the current repository instead.

The main components are `apps/console`, `apps/mobile`, `services/api`, `services/voice_worker`, `services/geo_worker`, shared packages under `packages/`, and synthetic-data tooling under `tools/synth`. The API persists data in PostgreSQL/PostGIS; Redis and MinIO support the local Compose stack. **Caddy is the only service that publishes a host port** and serves console, mobile, API, WebSocket, tiles, and optional Grafana traffic on that same origin.

```mermaid
flowchart LR
  B[Browser] -->|one TCP port: PUBLIC_PORT| C[Caddy]
  C -->|/| UI[Console]
  C -->|/api/*, /ws/*| API[FastAPI]
  C -->|/m/*| M[Expo web]
  C -->|/tiles/*| T[PMTiles files]
  C -->|/media/*| API
  C -->|/grafana/* optional| G[Grafana]
  API --> D[(PostgreSQL)]
  API --> R[(Redis)]
  API --> S[(MinIO)]
```

| Path | Route |
|---|---|
| `/` | Console static build |
| `/api/*` | FastAPI; `/api` is stripped before proxying |
| `/ws/*` | FastAPI WebSockets; `/ws` is stripped before proxying |
| `/m/*` | Expo web build |
| `/tiles/*` | Self-hosted static files with byte-range support |
| `/media/*` | FastAPI only; **TODO(confirm):** signed-media handler is not implemented in this checkout |
| `/grafana/*` | Optional Grafana protected by Caddy Basic Auth and Grafana login |
| `/healthz` | API health endpoint |

Cloud uses HTTPS on port 443 with TLS 1.3 and Let's Encrypt TLS-ALPN-01; port 80 is neither opened nor used for redirects. Local HTTP demo mode uses port 8080 and binds to loopback by default. Caddy handles WebSocket upgrades on the same origin. Tunnel-only application mode binds Caddy to loopback, closes public application ingress, and forwards the listener over SSH. See [docs/infrastructure.md](docs/infrastructure.md) for the network map, deployment, and troubleshooting.

For Google Cloud Compute Engine deployment, see [docs/gcp-deployment.md](docs/gcp-deployment.md). It uses the same Compose application and single-port routing model, with separate OpenTofu state under `infra/gcp/`.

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

Compose defaults to local HTTP on port 8080. For a self-signed HTTPS demo, explicitly set `CADDY_TLS_MODE=internal` and `PUBLIC_PORT=443`; trust the Caddy local CA only on a device you control. Do not use fallback credentials outside local development.

## Demo data and accounts

The Compose `init` service applies migrations and inserts three synthetic scaffold records once per database volume. For a localhost-only console demo, set `DEMO_AUTH_ENABLED=true`, `PUBLIC_BIND_ADDRESS=127.0.0.1`, `DEMO_ADMIN_PASSWORD=admin`, and `DEMO_USER_PASSWORD=user` in `.env`, then rebuild the console and API with `docker compose up -d --build`. Sign in as `admin` / `admin` for the admin role or `user` / `user` for the operator role. Passwords are hashed with Argon2id; Caddy refuses to start demo auth unless it binds to loopback. These intentionally weak credentials are for local demonstration only and must never be enabled on a public host. The mobile UI's fixed demo OTP `123456` is not authentication. `make seed` is intentionally a no-op.

The optional generator creates fictional calls, reports, locations, and accounts. Its audio option uses generic Piper TTS voices; it does not use real callers or clone real people. See [tools/synth/README.md](tools/synth/README.md) for generation details.

## Tests and development

Run the repository test suite with:

```sh
make test
```

For the full Docker single-port integration check (Docker, Compose, `jq`, `ss`, and Playwright Chromium required), run:

```sh
bash tests/e2e/single_port.sh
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
