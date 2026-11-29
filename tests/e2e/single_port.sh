#!/usr/bin/env bash
set -Eeuo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"

for command in docker curl jq ss npx mktemp; do
  if ! command -v "$command" >/dev/null 2>&1; then
    printf 'Missing required command: %s\n' "$command" >&2
    exit 1
  fi
done
docker compose version >/dev/null

export COMPOSE_PROJECT_NAME="kibichi-single-port-e2e-${$}"
network_octet=$(( ${$} % 250 + 1 ))
export INTERNAL_SUBNET="172.31.${network_octet}.0/24"
export CADDY_INTERNAL_IP="172.31.${network_octet}.254"
export PUBLIC_PORT="${E2E_PUBLIC_PORT:-8080}"
export DOMAIN=localhost
export CADDY_TLS_MODE=off
export GRAFANA_ENABLED=true
export PUBLIC_BASE_URL=
export GF_SERVER_ROOT_URL="http://localhost:${PUBLIC_PORT}/grafana/"
export E2E_CONSOLE_TOKEN_SECRET=single-port-e2e-secret-not-for-production-000000
export CONSOLE_TOKEN_SECRET="$E2E_CONSOLE_TOKEN_SECRET"
export GRAFANA_PROXY_USER="${GRAFANA_PROXY_USER:-admin}"
export GRAFANA_PROXY_PASSWORD="${GRAFANA_PROXY_PASSWORD:-change-me-proxy-local-only}"
export E2E_BASE_URL="http://localhost:${PUBLIC_PORT}"

fixture="$(mktemp tiles/single-port-range.XXXXXX)"
cleanup() {
  local status=$?
  rm -f -- "$fixture"
  if [[ "${KEEP_STACK:-0}" != 1 ]]; then
    docker compose --profile monitoring down --remove-orphans >/dev/null || true
  fi
  exit "$status"
}
trap cleanup EXIT
printf '0123456789abcdef\n' >"$fixture"
export E2E_RANGE_PATH="/tiles/${fixture##*/}"

docker compose --profile monitoring up --build --detach

healthy=false
for ((attempt = 0; attempt < 120; attempt += 1)); do
  containers="$(docker compose --profile monitoring ps --all --format json)"
  if printf '%s\n' "$containers" | jq -s -e '
    (if length == 1 and (.[0] | type) == "array" then .[0] else . end) as $items
    | ["caddy", "api", "voice-worker", "geo-worker", "postgres", "redis", "minio",
       "console", "init", "audit-verifier", "otel-collector", "tempo", "prometheus",
       "grafana", "loki", "alloy"] - [$items[].Service] | length == 0
      and all($items[];
        if .Service == "console" or .Service == "init"
        then .State == "exited" and .ExitCode == 0
        else .State == "running" and ((.Health // "") == "" or .Health == "healthy")
        end)
  ' >/dev/null; then
    healthy=true
    break
  fi
  sleep 5
done
if [[ "$healthy" != true ]]; then
  docker compose --profile monitoring ps --all
  printf 'Compose services did not become healthy within 10 minutes.\n' >&2
  exit 1
fi

published="$(docker compose --profile monitoring ps --format json | jq -s '
  (if length == 1 and (.[0] | type) == "array" then .[0] else . end)
  | [.[] as $service | $service.Publishers[]? | select((.PublishedPort // 0) > 0) | . + {Service: $service.Service}]
')"
if [[ "$(jq 'length' <<<"$published")" -ne 1 ]] \
  || ! jq -e --arg port "$PUBLIC_PORT" \
    '.[0].Service == "caddy" and ([.[0].PublishedPort, .[0].TargetPort] | all(tostring == $port)) and .[0].Protocol == "tcp"' \
    <<<"$published" >/dev/null; then
  printf 'Expected exactly one published TCP port, %s; got: %s\n' "$PUBLIC_PORT" "$published" >&2
  exit 1
fi
if ! ss -ltnH "sport = :${PUBLIC_PORT}" | grep -q .; then
  printf 'No host listener found on PUBLIC_PORT=%s.\n' "$PUBLIC_PORT" >&2
  exit 1
fi

for port in 80 443 2019 3000 5432 6379 8000 8081 8082 9000 9001 9090 3100 3200 4317 4318 55678 55679 12345; do
  if curl --silent --show-error --max-time 2 "http://127.0.0.1:${port}/" >/dev/null 2>&1; then
    printf 'Internal service port %s is unexpectedly reachable from the host.\n' "$port" >&2
    exit 1
  fi
done

curl --fail --silent --show-error "${E2E_BASE_URL}/healthz" >/dev/null
curl --fail --silent --show-error "${E2E_BASE_URL}/api/healthz" >/dev/null
npx --no-install playwright test --config apps/console/playwright.single-port.config.ts
