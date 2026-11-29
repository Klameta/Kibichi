#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
INFRA_DIR="$SCRIPT_DIR/infra"
TFVARS_EXAMPLE="$INFRA_DIR/terraform.tfvars.example"
TFVARS_FILE="$INFRA_DIR/terraform.tfvars"
SSH_PRIVATE_KEY="$HOME/.ssh/id_ed25519"
SSH_PUBLIC_KEY="$SSH_PRIVATE_KEY.pub"
OCI_CONFIG="$HOME/.oci/config"

MODE="local"
YES=false
CAPACITY_RETRIES="${OCI_CAPACITY_RETRIES:-5}"
BOOTSTRAP_TIMEOUT="${OCI_BOOTSTRAP_TIMEOUT_SECONDS:-1800}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT_SECONDS:-900}"
TEMP_FILES=()

if [[ -t 1 && -n "${TERM:-}" && "$TERM" != "dumb" ]]; then
  COLOR_BLUE=$'\033[1;34m'
  COLOR_GREEN=$'\033[1;32m'
  COLOR_YELLOW=$'\033[1;33m'
  COLOR_RED=$'\033[1;31m'
  COLOR_RESET=$'\033[0m'
else
  COLOR_BLUE=""
  COLOR_GREEN=""
  COLOR_YELLOW=""
  COLOR_RED=""
  COLOR_RESET=""
fi

cleanup() {
  local path
  for path in "${TEMP_FILES[@]}"; do
    rm -f -- "$path"
  done
}
trap cleanup EXIT

step() {
  printf '\n%s==>%s %s\n' "$COLOR_BLUE" "$COLOR_RESET" "$*"
}

success() {
  printf '%sOK%s %s\n' "$COLOR_GREEN" "$COLOR_RESET" "$*"
}

warning() {
  printf '%s!%s %s\n' "$COLOR_YELLOW" "$COLOR_RESET" "$*" >&2
}

fail() {
  printf '%sError:%s %s\n' "$COLOR_RED" "$COLOR_RESET" "$*" >&2
  exit 1
}

usage() {
  cat <<'USAGE'
Usage: bash start.bash [--help] [--yes] [--capacity-retries N] [--on-vm]

Default mode provisions the OCI VM from infra/, waits for its bootstrap marker,
and prints the application URL and follow-up commands.
  --yes                 Do not prompt; requires OCI_COMPARTMENT_OCID and, when
                        it is not in the OCI profile, OCI_REGION.
  --capacity-retries N  Retry OCI host-capacity failures after 60 seconds.
                        Default: OCI_CAPACITY_RETRIES or 5.
  --help                Show this help.

On the VM:
  --on-vm               Pull available images, build/start the Compose stack,
                        wait for healthchecks, and GET /healthz.

Optional environment:
  OCI_PROFILE, OCI_COMPARTMENT_OCID, OCI_REGION, ALLOWED_SSH_CIDR,
  APP_REPO_URL, APP_REPO_BRANCH, OCI_NAME_PREFIX,
  OCI_BOOTSTRAP_TIMEOUT_SECONDS (default 1800),
  HEALTH_TIMEOUT_SECONDS (default 900).
USAGE
}

while (($# > 0)); do
  case "$1" in
    --help|-h)
      usage
      exit 0
      ;;
    --yes|-y)
      YES=true
      shift
      ;;
    --on-vm)
      MODE="vm"
      shift
      ;;
    --capacity-retries)
      (($# >= 2)) || fail "--capacity-retries requires a non-negative integer."
      CAPACITY_RETRIES="$2"
      shift 2
      ;;
    *)
      fail "Unknown option. Use --help for usage."
      ;;
  esac
done

is_positive_integer() {
  [[ "$1" =~ ^[1-9][0-9]{0,4}$ ]] && ((10#$1 <= 86400))
}

is_valid_retry_count() {
  [[ "$1" =~ ^[0-9]{1,2}$ ]] && ((10#$1 <= 20))
}

validate_timeouts() {
  is_positive_integer "$BOOTSTRAP_TIMEOUT" || fail "OCI_BOOTSTRAP_TIMEOUT_SECONDS must be between 1 and 86400."
  is_positive_integer "$HEALTH_TIMEOUT" || fail "HEALTH_TIMEOUT_SECONDS must be between 1 and 86400."
}

compose_healthchecks_ready() {
  local container_ids container_id inspection state health pending
  container_ids="$(docker compose ps --all --quiet)"
  [[ -n "$container_ids" ]] || return 1
  pending=0

  while IFS= read -r container_id; do
    [[ -n "$container_id" ]] || continue
    if ! inspection="$(docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id" 2>/dev/null)"; then
      pending=1
      continue
    fi
    read -r state health <<<"$inspection"
    if [[ "$health" == "none" ]]; then
      continue
    fi
    if [[ "$state" != "running" || "$health" != "healthy" ]]; then
      pending=1
    fi
  done <<<"$container_ids"

  ((pending == 0))
}

wait_for_compose_health() {
  local deadline
  deadline=$((SECONDS + HEALTH_TIMEOUT))
  step "Waiting for all Compose healthchecks (up to ${HEALTH_TIMEOUT}s)."
  while ((SECONDS < deadline)); do
    if compose_healthchecks_ready; then
      success "All running Compose healthchecks are healthy."
      return
    fi
    sleep 5
  done
  fail "Compose healthchecks did not all become healthy before the timeout."
}

run_on_vm() {
  local public_port deadline health_url pull_log up_log port_mapping scheme domain tls_mode
  local -a curl_args=()
  [[ "$(uname -s)" == "Linux" ]] || fail "--on-vm must run on the Linux server."
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed."
  command -v curl >/dev/null 2>&1 || fail "curl is not installed."
  docker compose version >/dev/null 2>&1 || fail "The Docker Compose plugin is not installed."
  docker info >/dev/null 2>&1 || fail "Docker is not running or the current user cannot access it."
  [[ -f "$SCRIPT_DIR/.env" ]] || fail "Missing .env; create it from .env.example before starting the stack."
  validate_timeouts

  cd "$SCRIPT_DIR"
  step "Pulling available Compose images."
  pull_log="$(mktemp)"
  TEMP_FILES+=("$pull_log")
  if docker compose pull --ignore-buildable >"$pull_log" 2>&1; then
    success "Available images pulled."
  else
    warning "Some image pulls failed; continuing so buildable services can be built locally."
  fi

  step "Building and starting the Compose stack."
  up_log="$(mktemp)"
  TEMP_FILES+=("$up_log")
  if ! docker compose up -d --build >"$up_log" 2>&1; then
    fail "Compose startup failed; command output was suppressed to avoid exposing environment values."
  fi
  success "Compose services started."

  wait_for_compose_health

  env_value() {
    local key="$1"
    sed -n "s/^${key}=//p" "$SCRIPT_DIR/.env" | tail -n 1
  }
  public_port="${PUBLIC_PORT:-$(env_value PUBLIC_PORT)}"
  public_port="${public_port:-8080}"
  domain="${DOMAIN:-$(env_value DOMAIN)}"
  domain="${domain:-localhost}"
  tls_mode="${CADDY_TLS_MODE:-$(env_value CADDY_TLS_MODE)}"
  tls_mode="${tls_mode:-off}"
  [[ "$public_port" =~ ^[0-9]{1,5}$ ]] || fail "PUBLIC_PORT must be a valid TCP port."
  ((10#$public_port >= 1 && 10#$public_port <= 65535)) || fail "PUBLIC_PORT must be between 1 and 65535."
  if port_mapping="$(docker compose port caddy "$public_port" 2>/dev/null)"; then
    port_mapping="${port_mapping%%$'\n'*}"
    [[ "$port_mapping" =~ :([0-9]{1,5})$ ]] || fail "Could not determine Caddy's published application port."
    [[ "${BASH_REMATCH[1]}" == "$public_port" ]] || fail "Caddy's published host port does not match PUBLIC_PORT."
  else
    fail "Could not determine Caddy's published application port."
  fi
  if [[ "$tls_mode" != "off" ]]; then
    scheme="https"
  else
    scheme="http"
  fi
  health_url="${scheme}://${domain}:${public_port}/healthz"
  curl_args+=(--resolve "${domain}:${public_port}:127.0.0.1")
  deadline=$((SECONDS + HEALTH_TIMEOUT))
  step "Checking GET /healthz."
  while ((SECONDS < deadline)); do
    if [[ "$tls_mode" == "internal" ]]; then
      if curl --silent --fail --insecure --max-time 5 --request GET "${curl_args[@]}" "$health_url" >/dev/null 2>&1; then
        success "GET /healthz succeeded."
        docker compose ps
        return
      fi
    elif curl --silent --fail --max-time 5 --request GET "${curl_args[@]}" "$health_url" >/dev/null 2>&1; then
      success "GET /healthz succeeded."
      docker compose ps
      return
    fi
    sleep 5
  done
  fail "GET /healthz did not succeed before the timeout."
}

run_privileged() {
  if [[ "$EUID" -eq 0 ]]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    if [[ "$YES" == true ]]; then
      sudo -n "$@"
    else
      sudo "$@"
    fi
  else
    fail "Installing system prerequisites requires root or sudo."
  fi
}

install_missing_tools() {
  local -a packages=()
  local manager=""

  if ! command -v curl >/dev/null 2>&1; then
    packages+=(curl)
  fi
  if ! command -v git >/dev/null 2>&1; then
    packages+=(git)
  fi
  if ! command -v ssh >/dev/null 2>&1 || ! command -v ssh-keygen >/dev/null 2>&1; then
    packages+=(openssh)
  fi
  if ((${#packages[@]} == 0)); then
    return 0
  fi

  if command -v apt-get >/dev/null 2>&1; then
    manager="apt"
    local -a apt_packages=()
    local package
    for package in "${packages[@]}"; do
      case "$package" in
        openssh) apt_packages+=(openssh-client) ;;
        *) apt_packages+=("$package") ;;
      esac
    done
    apt_packages+=(ca-certificates)
    step "Installing missing prerequisites with apt."
    run_privileged apt-get update -qq
    run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${apt_packages[@]}"
  elif command -v dnf >/dev/null 2>&1; then
    manager="dnf"
    local -a rpm_packages=()
    local package
    for package in "${packages[@]}"; do
      case "$package" in
        openssh) rpm_packages+=(openssh-clients) ;;
        *) rpm_packages+=("$package") ;;
      esac
    done
    step "Installing missing prerequisites with dnf."
    run_privileged dnf install -y "${rpm_packages[@]}"
  elif command -v yum >/dev/null 2>&1; then
    manager="yum"
    local -a rpm_packages=()
    local package
    for package in "${packages[@]}"; do
      case "$package" in
        openssh) rpm_packages+=(openssh-clients) ;;
        *) rpm_packages+=("$package") ;;
      esac
    done
    step "Installing missing prerequisites with yum."
    run_privileged yum install -y "${rpm_packages[@]}"
  elif command -v brew >/dev/null 2>&1; then
    manager="brew"
    local -a brew_packages=()
    local package
    for package in "${packages[@]}"; do
      case "$package" in
        openssh) brew_packages+=(openssh) ;;
        *) brew_packages+=("$package") ;;
      esac
    done
    step "Installing missing prerequisites with Homebrew."
    brew install "${brew_packages[@]}"
  else
    fail "Missing prerequisites could not be installed: no supported package manager was found."
  fi

  [[ -n "$manager" ]] || fail "Prerequisite installation failed."
  command -v curl >/dev/null 2>&1 || fail "curl is still unavailable after installation."
  command -v git >/dev/null 2>&1 || fail "git is still unavailable after installation."
  command -v ssh >/dev/null 2>&1 || fail "ssh is still unavailable after installation."
  command -v ssh-keygen >/dev/null 2>&1 || fail "ssh-keygen is still unavailable after installation."
}

install_opentofu() {
  local installer
  if command -v brew >/dev/null 2>&1; then
    step "Installing OpenTofu with Homebrew."
    brew install opentofu
  else
    installer="$(mktemp)"
    TEMP_FILES+=("$installer")
    step "Installing OpenTofu with the official installer."
    curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
      https://get.opentofu.org/install-opentofu.sh --output "$installer"
    if [[ "$YES" == true && "$EUID" -ne 0 ]]; then
      command -v sudo >/dev/null 2>&1 || fail "Non-interactive OpenTofu installation requires root or sudo."
      sudo -n true || fail "Non-interactive OpenTofu installation requires cached sudo access."
    fi
    sh "$installer" --install-method auto --root-method auto
  fi
  command -v tofu >/dev/null 2>&1 || fail "OpenTofu installation completed, but tofu is not on PATH."
}

install_oci_cli() {
  local installer
  installer="$(mktemp)"
  TEMP_FILES+=("$installer")
  step "Installing the OCI CLI because ~/.oci/config is missing."
  curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
    https://raw.githubusercontent.com/oracle/oci-cli/master/scripts/install/install.sh \
    --output "$installer"
  bash "$installer" --accept-all-defaults --install-dir "$HOME/lib/oracle-cli" --exec-dir "$HOME/bin" --no-tty
  export PATH="$HOME/bin:$PATH"
}

ensure_oci_config() {
  local profile oci_bin
  profile="${OCI_PROFILE:-DEFAULT}"
  [[ "$profile" =~ ^[A-Za-z0-9_-]+$ ]] || fail "OCI_PROFILE has an invalid format."

  if [[ -f "$OCI_CONFIG" ]]; then
    awk -v section="[$profile]" '
      {
        line = $0
        gsub(/^[ \t]+|[ \t]+$/, "", line)
        if (line == section) found = 1
      }
      END { exit !found }
    ' "$OCI_CONFIG" || fail "The selected OCI profile is missing from ~/.oci/config."
    return
  fi

  if ! command -v oci >/dev/null 2>&1 && [[ ! -x "$HOME/bin/oci" ]]; then
    install_oci_cli
  fi
  if [[ -x "$HOME/bin/oci" ]]; then
    oci_bin="$HOME/bin/oci"
  else
    oci_bin="$(command -v oci || true)"
  fi
  [[ -n "$oci_bin" ]] || fail "OCI CLI installation did not provide the oci command."

  if [[ "$YES" == true || ! -t 0 ]]; then
    fail "OCI credentials are not configured. Run '$oci_bin setup config' interactively, then rerun this script."
  fi
  step "Creating the missing OCI CLI profile; the OCI setup wizard will request authentication details."
  "$oci_bin" setup config --config-location "$OCI_CONFIG" --profile-name "$profile"
  [[ -f "$OCI_CONFIG" ]] || fail "OCI setup did not create ~/.oci/config."
  chmod 0600 "$OCI_CONFIG"
}

oci_config_region() {
  local profile="$1"
  awk -F= -v section="[$profile]" '
    {
      line = $0
      gsub(/^[ \t]+|[ \t]+$/, "", line)
      if (line == section) {
        in_profile = 1
        next
      }
      if (line ~ /^\[/) {
        in_profile = 0
      }
      if (in_profile && $1 ~ /^[ \t]*region[ \t]*$/) {
        value = substr($0, index($0, "=") + 1)
        gsub(/^[ \t]+|[ \t\r]+$/, "", value)
        gsub(/^"/, "", value)
        gsub(/"$/, "", value)
        print value
        exit
      }
    }
  ' "$OCI_CONFIG"
}

ensure_ssh_key() {
  local derived_key
  install -d -m 0700 "$HOME/.ssh"
  if [[ ! -e "$SSH_PRIVATE_KEY" && ! -e "$SSH_PUBLIC_KEY" ]]; then
    step "Generating ~/.ssh/id_ed25519 for VM access."
    ssh-keygen -q -t ed25519 -N "" -f "$SSH_PRIVATE_KEY" -C "kibichi-oci"
  elif [[ ! -s "$SSH_PRIVATE_KEY" ]]; then
    fail "An SSH public key exists without its private key; refusing to overwrite it."
  elif [[ ! -s "$SSH_PUBLIC_KEY" ]]; then
    derived_key="$(mktemp "$HOME/.ssh/id_ed25519.pub.XXXXXX")"
    TEMP_FILES+=("$derived_key")
    if [[ "$YES" == true ]]; then
      if ! ssh-keygen -y -P "" -f "$SSH_PRIVATE_KEY" >"$derived_key" 2>/dev/null; then
        fail "The public key is missing and cannot be derived non-interactively from the private key."
      fi
    elif ! ssh-keygen -y -f "$SSH_PRIVATE_KEY" >"$derived_key"; then
      fail "Could not derive the SSH public key from ~/.ssh/id_ed25519."
    fi
    chmod 0644 "$derived_key"
    mv -- "$derived_key" "$SSH_PUBLIC_KEY"
  fi
  chmod 0600 "$SSH_PRIVATE_KEY"
  chmod 0644 "$SSH_PUBLIC_KEY"
}

valid_ipv4_cidr() {
  local cidr="$1" address prefix octet
  local -a octets=()
  [[ "$cidr" == */* ]] || return 1
  address="${cidr%/*}"
  prefix="${cidr##*/}"
  [[ "$prefix" =~ ^[0-9]{1,2}$ ]] || return 1
  ((10#$prefix <= 32)) || return 1
  IFS='.' read -r -a octets <<<"$address"
  ((${#octets[@]} == 4)) || return 1
  for octet in "${octets[@]}"; do
    [[ "$octet" =~ ^[0-9]{1,3}$ ]] || return 1
    ((10#$octet <= 255)) || return 1
  done
  [[ "$cidr" != "0.0.0.0/0" ]]
}

detect_ssh_cidr() {
  local detected_ip
  if [[ -n "${ALLOWED_SSH_CIDR:-}" ]]; then
    valid_ipv4_cidr "$ALLOWED_SSH_CIDR" || fail "ALLOWED_SSH_CIDR must be a valid IPv4 CIDR other than 0.0.0.0/0."
    printf '%s\n' "$ALLOWED_SSH_CIDR"
    return
  fi
  detected_ip="$(curl -4 --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
    --connect-timeout 5 --max-time 10 https://api.ipify.org 2>/dev/null || true)"
  [[ "$detected_ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || fail "Could not detect a public IPv4 address; set ALLOWED_SSH_CIDR and retry."
  valid_ipv4_cidr "${detected_ip}/32" || fail "The public IP service returned an invalid IPv4 address."
  printf '%s/32\n' "$detected_ip"
}

valid_compartment_ocid() {
  [[ "$1" =~ ^ocid1[.]compartment[.][A-Za-z0-9._-]+$ ]]
}

valid_region() {
  [[ "$1" =~ ^[a-z]{2}-[a-z0-9-]+-[0-9]+$ ]]
}

valid_repo_url() {
  local url="$1"
  [[ "$url" == https://* ]] || return 1
  [[ "$url" != *"@"* && "$url" != *"?"* && "$url" != *"#"* && "$url" != *" "* ]]
  [[ "$url" != *'"'* && "$url" != *\\* && "$url" != *'|'* ]]
  [[ "$url" == https://*/* ]]
}

discover_repo_url() {
  local origin
  origin="$(git -C "$SCRIPT_DIR" remote get-url origin 2>/dev/null || true)"
  case "$origin" in
    git@github.com:*)
      origin="https://github.com/${origin#git@github.com:}"
      ;;
    ssh://git@github.com/*)
      origin="https://github.com/${origin#ssh://git@github.com/}"
      ;;
  esac
  printf '%s\n' "$origin"
}

discover_repo_branch() {
  local branch
  branch="$(git -C "$SCRIPT_DIR" branch --show-current 2>/dev/null || true)"
  if [[ -z "$branch" ]]; then
    branch="$(git -C "$SCRIPT_DIR" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
    branch="${branch#origin/}"
  fi
  printf '%s\n' "${branch:-main}"
}

prompt_value() {
  local variable_name="$1" prompt_text="$2" value="$3"
  if [[ -n "$value" ]]; then
    printf '%s\n' "$value"
    return
  fi
  [[ "$YES" != true && -t 0 ]] || fail "Set ${variable_name} before non-interactive provisioning."
  printf '%s' "$prompt_text" >&2
  IFS= read -r value || fail "No value was provided for ${variable_name}."
  [[ -n "$value" ]] || fail "${variable_name} cannot be empty."
  printf '%s\n' "$value"
}

write_tfvars_from_example() {
  local compartment region allowed_ssh_cidr repo_url repo_branch name_prefix profile temp_tfvars
  compartment="${TF_VAR_compartment_ocid:-${OCI_COMPARTMENT_OCID:-}}"
  compartment="$(prompt_value OCI_COMPARTMENT_OCID 'OCI compartment OCID: ' "$compartment")"
  valid_compartment_ocid "$compartment" || fail "The supplied compartment OCID has an invalid format."

  profile="${OCI_PROFILE:-DEFAULT}"
  region="${TF_VAR_region:-${OCI_REGION:-}}"
  if [[ -z "$region" ]]; then
    region="$(oci_config_region "$profile" 2>/dev/null || true)"
  fi
  region="$(prompt_value OCI_REGION 'OCI region (for example us-ashburn-1): ' "$region")"
  valid_region "$region" || fail "The supplied OCI region has an invalid format."

  allowed_ssh_cidr="$(detect_ssh_cidr)"
  printf 'Detected SSH source CIDR: %s\n' "$allowed_ssh_cidr"

  repo_url="${APP_REPO_URL:-$(discover_repo_url)}"
  valid_repo_url "$repo_url" || fail "APP_REPO_URL or the Git origin must be a public HTTPS URL without embedded credentials."
  repo_branch="${APP_REPO_BRANCH:-$(discover_repo_branch)}"
  [[ "$repo_branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]] || fail "APP_REPO_BRANCH has an invalid format."
  git -C "$SCRIPT_DIR" check-ref-format --branch "$repo_branch" >/dev/null 2>&1 || fail "APP_REPO_BRANCH is not a valid Git branch name."
  name_prefix="${OCI_NAME_PREFIX:-kibichi}"
  [[ "$name_prefix" =~ ^[A-Za-z0-9][A-Za-z0-9-]*$ ]] || fail "OCI_NAME_PREFIX has an invalid format."

  temp_tfvars="$(mktemp "$INFRA_DIR/.terraform.tfvars.XXXXXX")"
  TEMP_FILES+=("$temp_tfvars")
  awk \
    -v profile="$profile" \
    -v compartment="$compartment" \
    -v region="$region" \
    -v allowed_ssh_cidr="$allowed_ssh_cidr" \
    -v repo_url="$repo_url" \
    -v repo_branch="$repo_branch" \
    -v name_prefix="$name_prefix" '
      /^oci_profile[ \t]*=/ { printf "oci_profile = \"%s\"\n", profile; next }
      /^compartment_ocid[ \t]*=/ { printf "compartment_ocid = \"%s\"\n", compartment; next }
      /^region[ \t]*=/ { printf "region = \"%s\"\n", region; next }
      /^allowed_ssh_cidr[ \t]*=/ { printf "allowed_ssh_cidr = \"%s\"\n", allowed_ssh_cidr; next }
      /^app_repo_url[ \t]*=/ { printf "app_repo_url = \"%s\"\n", repo_url; next }
      /^app_repo_branch[ \t]*=/ { printf "app_repo_branch = \"%s\"\n", repo_branch; next }
      /^name_prefix[ \t]*=/ { printf "name_prefix = \"%s\"\n", name_prefix; next }
      { print }
    ' "$TFVARS_EXAMPLE" >"$temp_tfvars"
  chmod 0600 "$temp_tfvars"
  mv -- "$temp_tfvars" "$TFVARS_FILE"
  success "Created infra/terraform.tfvars from the example."
}

confirm_apply() {
  local answer
  if [[ "$YES" == true ]]; then
    return
  fi
  [[ -t 0 ]] || fail "Use --yes for non-interactive provisioning."
  printf 'Apply the OCI infrastructure now? [y/N] ' >&2
  IFS= read -r answer || fail "Apply confirmation was not received."
  [[ "$answer" == "y" || "$answer" == "Y" || "$answer" == "yes" || "$answer" == "YES" ]] || fail "Apply cancelled."
}

apply_with_capacity_retries() {
  local attempt=0 max_attempts=$((CAPACITY_RETRIES + 1)) apply_log
  apply_log="$(mktemp)"
  TEMP_FILES+=("$apply_log")
  while ((attempt < max_attempts)); do
    attempt=$((attempt + 1))
    step "Applying OCI infrastructure (attempt ${attempt}/${max_attempts})."
    if tofu -chdir="$INFRA_DIR" apply -auto-approve -input=false -no-color >"$apply_log" 2>&1; then
      success "OpenTofu apply completed."
      return
    fi
    if grep -Fq "Out of host capacity" "$apply_log" && ((attempt < max_attempts)); then
      warning "OCI reported Out of host capacity; retrying in 60 seconds."
      sleep 60
      continue
    fi
    if grep -Fq "Out of host capacity" "$apply_log"; then
      fail "OCI host capacity remained unavailable after ${CAPACITY_RETRIES} retries."
    fi
    fail "OpenTofu apply failed; output was suppressed to avoid exposing credentials."
  done
}

wait_for_vm_bootstrap() {
  local public_ip="$1" deadline
  deadline=$((SECONDS + BOOTSTRAP_TIMEOUT))
  step "Waiting for SSH and /var/lib/bootstrap.done (up to ${BOOTSTRAP_TIMEOUT}s)."
  while ((SECONDS < deadline)); do
    if ssh \
      -i "$SSH_PRIVATE_KEY" \
      -o BatchMode=yes \
      -o ConnectTimeout=8 \
      -o StrictHostKeyChecking=accept-new \
      "ubuntu@${public_ip}" \
      'test -f /var/lib/bootstrap.done' >/dev/null 2>&1; then
      success "VM bootstrap completed."
      return
    fi
    sleep 10
  done
  fail "The VM did not complete bootstrap before the timeout."
}

run_local() {
  local os allowed_ssh_cidr public_ip app_url ssh_target ssh_key_quoted
  is_valid_retry_count "$CAPACITY_RETRIES" || fail "OCI_CAPACITY_RETRIES must be an integer from 0 to 20."
  validate_timeouts
  [[ -d "$INFRA_DIR" && -f "$TFVARS_EXAMPLE" ]] || fail "The infra/ OpenTofu configuration is missing."
  os="$(uname -s)"
  case "$os" in
    Linux|Darwin) ;;
    MINGW*|MSYS*|CYGWIN*) fail "Run this script from WSL rather than native Windows Bash." ;;
    *) fail "This script supports Linux, macOS, and WSL." ;;
  esac

  install_missing_tools
  if ! command -v tofu >/dev/null 2>&1; then
    install_opentofu
  fi
  ensure_oci_config
  ensure_ssh_key

  if [[ ! -f "$TFVARS_FILE" ]]; then
    write_tfvars_from_example
  else
    allowed_ssh_cidr="$(detect_ssh_cidr)"
    printf 'Detected SSH source CIDR: %s\n' "$allowed_ssh_cidr"
    warning "Preserving existing infra/terraform.tfvars; review its allowed_ssh_cidr if your public IP changed."
  fi

  step "Initializing and validating the OpenTofu configuration."
  tofu -chdir="$INFRA_DIR" init -input=false
  tofu -chdir="$INFRA_DIR" validate
  if grep -Eq '^[[:space:]]*ssh_via_tunnel_only[[:space:]]*=[[:space:]]*true([[:space:]]*(#.*)?)?$' "$TFVARS_FILE"; then
    fail "start.bash needs SSH to confirm cloud-init completion; disable ssh_via_tunnel_only or use another bootstrap-verification method."
  fi
  confirm_apply
  apply_with_capacity_retries

  public_ip="$(tofu -chdir="$INFRA_DIR" output -raw public_ip)"
  app_url="$(tofu -chdir="$INFRA_DIR" output -raw app_url)"
  ssh_target="ubuntu@${public_ip}"
  printf -v ssh_key_quoted '%q' "$SSH_PRIVATE_KEY"
  wait_for_vm_bootstrap "$public_ip"

  printf '\nApplication: %s\n' "$app_url"
  printf 'SSH: ssh -i %s %s\n' "$ssh_key_quoted" "$ssh_target"
  printf 'Destroy: tofu -chdir=%q destroy\n' "$INFRA_DIR"
}

case "$MODE" in
  local) run_local ;;
  vm) run_on_vm ;;
  *) fail "Internal mode error." ;;
esac
