#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
INFRA_DIR="$REPO_ROOT/infra"

command -v tofu >/dev/null 2>&1 || {
  printf 'Error: tofu is required and must be on PATH.\n' >&2
  exit 1
}
command -v ssh >/dev/null 2>&1 || {
  printf 'Error: ssh is required and must be on PATH.\n' >&2
  exit 1
}

bash "$SCRIPT_DIR/ssh.bash" --configure-only
ssh_alias="$(tofu "-chdir=$INFRA_DIR" output -raw ssh_alias)"

printf 'Forwarding Grafana at http://localhost:3000 and Prometheus at http://localhost:9090. Press Ctrl-C to stop.\n'
exec ssh \
  -N \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -L 127.0.0.1:3000:127.0.0.1:3000 \
  -L 127.0.0.1:9090:127.0.0.1:9090 \
  "$ssh_alias"
