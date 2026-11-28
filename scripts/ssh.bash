#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
INFRA_DIR="$REPO_ROOT/infra"
KNOWN_HOSTS="$REPO_ROOT/.ssh/known_hosts"

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  printf 'Usage: bash scripts/ssh.bash [--configure-only]\n\nConnect to the deployed VM using OpenTofu outputs and a repository-pinned known_hosts file.\n'
  exit 0
fi
if [[ -n "${1:-}" && "$1" != "--configure-only" ]]; then
  fail "Unknown option '$1'. Use --help for usage."
fi

SSH_DIR="${HOME:?HOME must be set}/.ssh"
SSH_CONFIG="$SSH_DIR/config"
SSH_CONFIG_DIR="$SSH_DIR/config.d"

for command_name in tofu ssh; do
  command -v "$command_name" >/dev/null 2>&1 || fail "$command_name is required and must be on PATH."
done

tofu_output() {
  tofu "-chdir=$INFRA_DIR" output -raw "$1"
}

public_ip="$(tofu_output public_ip)"
private_key="$(tofu_output ssh_private_key_path)"
ssh_alias="$(tofu_output ssh_alias)"

[[ "$public_ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || fail "OpenTofu returned an invalid IPv4 address."
[[ "$ssh_alias" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]] || fail "OpenTofu returned an invalid SSH alias."
[[ -f "$private_key" ]] || fail "Private key not found at '$private_key'; generate it locally and apply its .pub file."

configure_ssh() {
  local include_line config_tmp alias_file alias_tmp
  include_line='Include ~/.ssh/config.d/*'

  mkdir -p "$SSH_DIR" "$SSH_CONFIG_DIR" "$REPO_ROOT/.ssh"
  chmod 700 "$SSH_DIR" "$SSH_CONFIG_DIR" "$REPO_ROOT/.ssh"
  touch "$KNOWN_HOSTS"
  chmod 600 "$KNOWN_HOSTS"

  if [[ ! -f "$SSH_CONFIG" ]] || [[ "$(head -n 1 "$SSH_CONFIG")" != "$include_line" ]]; then
    config_tmp="$(mktemp "$SSH_CONFIG.XXXXXX")"
    {
      printf '%s\n' "$include_line"
      if [[ -f "$SSH_CONFIG" ]]; then
        awk -v include_line="$include_line" '$0 != include_line' "$SSH_CONFIG"
      fi
    } >"$config_tmp"
    chmod 600 "$config_tmp"
    mv -- "$config_tmp" "$SSH_CONFIG"
  fi

  alias_file="$SSH_CONFIG_DIR/$ssh_alias"
  alias_tmp="$(mktemp "$alias_file.XXXXXX")"
  cat >"$alias_tmp" <<EOF
Host $ssh_alias
  HostName $public_ip
  User ubuntu
  IdentityFile "$private_key"
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile "$KNOWN_HOSTS"
  ServerAliveInterval 30
EOF
  chmod 600 "$alias_tmp"
  mv -- "$alias_tmp" "$alias_file"
}

case "${1:-}" in
  --configure-only)
    configure_ssh
    printf 'Configured SSH alias %s in %s\n' "$ssh_alias" "$SSH_CONFIG_DIR/$ssh_alias"
    ;;
  "")
    configure_ssh
    exec ssh \
      -i "$private_key" \
      -o StrictHostKeyChecking=accept-new \
      -o "UserKnownHostsFile=$KNOWN_HOSTS" \
      -o ServerAliveInterval=30 \
      -o IdentitiesOnly=yes \
      "ubuntu@$public_ip"
    ;;
esac
