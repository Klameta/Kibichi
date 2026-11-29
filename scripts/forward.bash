#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
INFRA_DIR="$REPO_ROOT/infra"

for command_name in tofu ssh; do
  command -v "$command_name" >/dev/null 2>&1 || {
    printf 'Error: %s is required and must be on PATH.\n' "$command_name" >&2
    exit 1
  }
done

public_port="$(tofu "-chdir=$INFRA_DIR" output -raw public_port)"
ssh_alias="$(tofu "-chdir=$INFRA_DIR" output -raw ssh_alias)"
app_hostname="$(tofu "-chdir=$INFRA_DIR" output -raw app_hostname)"
[[ "$public_port" =~ ^[0-9]{1,5}$ ]] || {
  printf 'Error: OpenTofu returned an invalid application port.\n' >&2
  exit 1
}
((10#$public_port >= 1 && 10#$public_port <= 65535)) || {
  printf 'Error: OpenTofu returned an invalid application port.\n' >&2
  exit 1
}
[[ "$ssh_alias" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]] || {
  printf 'Error: OpenTofu returned an invalid SSH alias.\n' >&2
  exit 1
}
[[ "$app_hostname" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] || {
  printf 'Error: OpenTofu returned an invalid application hostname.\n' >&2
  exit 1
}

bash "$SCRIPT_DIR/ssh.bash" --configure-only
printf 'Forwarding localhost:8443 to the VM application port %s. Press Ctrl-C to stop.\n' "$public_port"
if ((10#$public_port == 443)); then
  printf 'Open https://%s:8443. For this tunnel, make %s resolve to 127.0.0.1 on this client.\n' "$app_hostname" "$app_hostname"
  printf 'Tunnel-only deployments use Caddy internal TLS; trust its local CA before using the browser.\n'
else
  printf 'Open http://%s:8443. For this tunnel, make %s resolve to 127.0.0.1 on this client.\n' "$app_hostname" "$app_hostname"
fi
exec ssh \
  -N \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -L "127.0.0.1:8443:127.0.0.1:$public_port" \
  "$ssh_alias"
