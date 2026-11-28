# Kibichi

Kibichi is a multi-platform monorepo scaffold. Application and service behavior is intentionally not implemented yet.

## Quick start

Run these three commands from an empty directory; the clone populates it with the repository:

```sh
git clone https://github.com/Klameta/Kibichi.git .
cp .env.example .env
docker compose up --build
```

The scaffold includes a React console, an Expo mobile app, Python service packages, shared TypeScript packages, and placeholder configuration and API-contract files.

## Development

Use `make build`, `make test`, and `make lint` for local checks. With the local stack running, `make redteam` runs fixed-seed synthetic scoring attacks and `make load` runs the loopback-only k6 workload (k6 must be installed). Run `make evaluate` to regenerate the synthetic benchmark report at [docs/evaluation.md](docs/evaluation.md). See [docs/load-testing.md](docs/load-testing.md) for what the load scenarios do and their limits.

See [docs/README.md](docs/README.md) for the repository layout.
