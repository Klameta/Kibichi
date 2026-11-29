#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

command -v tofu >/dev/null 2>&1 || {
  printf 'Error: tofu is required and must be on PATH.\n' >&2
  exit 1
}
command -v ssh >/dev/null 2>&1 || {
  printf 'Error: ssh is required and must be on PATH.\n' >&2
  exit 1
}

bash "$SCRIPT_DIR/ssh.bash" --configure-only

exec bash "$SCRIPT_DIR/forward.bash"
