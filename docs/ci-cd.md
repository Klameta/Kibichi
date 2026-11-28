# CI, security, and deployment workflows

The GitHub Actions workflows run Python quality checks and tests with a 70% coverage gate, frontend lint/build/unit and Playwright/axe checks, container builds, dependency and code security scans, and a synthetic scoring safety evaluation. `security.yml` publishes a CycloneDX SBOM artifact for each run. All `uses:` actions are pinned to commit SHAs.

The current mypy gate covers the geo worker and synthetic-data generator, which are type-clean. It does not yet include the API, voice worker, or Python crypto package; their existing typing errors should be resolved before expanding that scope.

## Deployment configuration

The deploy workflow builds and pushes the API, voice worker, geo worker, Postgres, and console images to `ghcr.io/klameta/kibichi/<image>:<commit-sha>`. The staging and production hosts must already have this repository (including `docker-compose.yml`) at their configured deployment paths. The deploy step exports those exact commit image references before running `docker compose pull` and `docker compose up -d`.

Configure these repository secrets:

| Secret | Purpose |
| --- | --- |
| `STAGING_SSH_HOST`, `STAGING_SSH_USER` | SSH destination for staging |
| `STAGING_SSH_PRIVATE_KEY`, `STAGING_SSH_KNOWN_HOSTS` | Staging SSH identity and pinned host keys |
| `GHCR_USERNAME`, `GHCR_READ_TOKEN` | Read-only GHCR credentials installed on each host during deployment |
| `PRODUCTION_SSH_HOST`, `PRODUCTION_SSH_USER` | SSH destination for production |
| `PRODUCTION_SSH_PRIVATE_KEY`, `PRODUCTION_SSH_KNOWN_HOSTS` | Production SSH identity and pinned host keys |

Configure these repository variables:

| Variable | Purpose |
| --- | --- |
| `STAGING_DEPLOY_PATH`, `PRODUCTION_DEPLOY_PATH` | Absolute paths to the checked-out Compose deployment on each host |
| `STAGING_HEALTHCHECK_URL`, `PRODUCTION_HEALTHCHECK_URL` | Public health-check URLs, including `/healthz` |

Create GitHub Environments named `staging` and `production`. Add required reviewers to the `production` environment's deployment protection rules; this is what pauses the production job for manual approval after staging succeeds. Restrict the GHCR read token to package-read access and use different SSH keys for staging and production.

## Evaluation scope

The current benchmark evaluates the scoring combiner's metadata-only/no-evidence safety baseline against generated fictional calls. Missing evidence remains neutral rather than being treated as negative. The synthetic data generator does not yet provide an end-to-end inference adapter for every live evidence source; the workflow's reported protection rate should not be interpreted as a calibrated operational-model accuracy metric.
