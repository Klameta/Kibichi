# OCI infrastructure

This page documents the OCI deployment. For Google Cloud Compute Engine deployment, see [GCP deployment](gcp-deployment.md). Both use the same Compose application and single-port routing model, but have separate cloud resources and OpenTofu state.

This guide describes the checked-in OpenTofu configuration and the behavior of `start.bash`, cloud-init, and Docker Compose. Values or recovery procedures that are not established by those files are marked **TODO(confirm)**.

## 1. Prerequisites

1. Use Bash on Linux, macOS, or WSL, with Git and an OCI account that can create compute and networking resources. `start.bash` installs missing curl, Git, SSH tools, and OpenTofu where its supported package/install path is available. It installs the OCI CLI and runs its setup wizard only when `~/.oci/config` is missing.
2. The OpenTofu configuration requires version 1.8 or newer and reads OCI credentials from the selected profile in `~/.oci/config`; `oci_profile` defaults to `DEFAULT`. To run repository infrastructure checks, install Make, TFLint, and Trivy too. The Makefile's `infra-check` target runs formatting, validation, mock-provider tests, TFLint, and Trivy configuration scanning without cloud credentials.
3. Generate an SSH key locally. `start.bash` creates `~/.ssh/id_ed25519` if needed; that automatically generated key has no passphrase, so protect the private file and the machine holding it. OpenTofu reads only the `.pub` file.

## 2. Prepare OCI credentials

1. In the OCI Console, find the **tenancy OCID** under your profile or tenancy details; find your **user OCID** under **Identity & Security → Users → your user**; and find the **compartment OCID** under **Identity & Security → Compartments → your target compartment**. The region selector shows the region identifier to use, such as `us-ashburn-1`.
2. On the user details page, open **API Keys** and add an API signing key. You can generate a key pair in the console or add a public key you generated locally. Download or retain the private signing key outside the repository, and copy the fingerprint shown by OCI. **TODO(confirm):** OCI Console menu labels can vary by tenancy UI version.
3. If creating the profile manually, add the following to `~/.oci/config`, replacing all example values. The `key_file` points to the local private signing key; do not paste its contents into the config or repository.

   ```ini
   [DEFAULT]
   user=ocid1.user.oc1..replace_with_user_ocid
   fingerprint=replace_with_api_key_fingerprint
   tenancy=ocid1.tenancy.oc1..replace_with_tenancy_ocid
   region=us-ashburn-1
   key_file=~/.oci/oci_api_key.pem
   ```

4. Restrict permissions on the private signing key:

   ```sh
   chmod 600 ~/.oci/oci_api_key.pem
   ```

   The `oci_profile` value in `infra/terraform.tfvars` must match the section name in this file. `start.bash` can invoke the OCI setup wizard if the config file does not exist; an existing file is preserved.

## 3. Deploy the VM

1. Clone the repository into an empty directory:

   ```sh
   git clone https://github.com/Klameta/Kibichi.git
   ```

2. Enter the checkout and start provisioning:

   ```sh
   cd Kibichi
   ./start.bash
   ```

   If the script is not executable in your checkout, run this from the repository root:

   ```sh
   bash start.bash
   ```

   On first run, it copies `infra/terraform.tfvars.example` to the ignored `infra/terraform.tfvars`, asks for values it cannot infer (including compartment and region), detects your public IPv4 address for `allowed_ssh_cidr`, and preserves any existing tfvars file. Set `OCI_PROFILE`, `OCI_COMPARTMENT_OCID`, `OCI_REGION`, or `ALLOWED_SSH_CIDR` before running if you want to supply these values non-interactively. Use `--yes` only when the required values and OCI credentials are already available.
3. The script initializes and validates OpenTofu, then applies the configuration, retrying a recognized host-capacity failure every 60 seconds. It then waits for SSH and `/var/lib/bootstrap.done`; cloud-init installs Docker, configures the VM, generates values marked `GENERATE` in `.env.example`, and starts the Compose stack. The script prints the HTTPS application URL, SSH command, and destroy command when the bootstrap marker appears.
4. To choose a custom domain, set `domain` in the ignored `infra/terraform.tfvars` before provisioning and point its DNS A record to the VM's public IP. An empty value selects `<public-ip-with-dashes>.sslip.io`. Do not repeatedly destroy/recreate the VM or Caddy data just to retry certificate issuance.

## 4. One-port routing, HTTPS, and firewall

Only Caddy publishes a host port. Its single listener is configured by `PUBLIC_PORT`: cloud deployments default to HTTPS on `443`; local demo mode defaults to HTTP on `8080` and binds to loopback. Cloud bootstrap binds publicly only when public app ingress is selected; app tunnel-only mode binds to loopback. All other application and infrastructure services are reachable only over Docker's internal network. HTTP-01 is unavailable because port 80 is not opened or published; Caddy uses Let's Encrypt TLS-ALPN-01 on TCP 443 and automatic HTTP redirects are disabled. Caddy requires TLS 1.3, sets HSTS and security headers, and limits request bodies to 2 MiB. The API applies device/IP rate flags to reports without rejecting or dropping signals.

```mermaid
flowchart LR
  B[Browser] -->|one TCP port: PUBLIC_PORT| C[Caddy]
  C -->|/| UI[Console static build]
  C -->|/api/* strip prefix| API[FastAPI]
  C -->|/ws/* strip prefix, WebSocket| API
  C -->|/m/*| M[Expo web build]
  C -->|/tiles/* byte ranges| T[tiles volume]
  C -->|/media/*| API
  C -->|/grafana/* guarded| G[Optional Grafana]
  C -->|/healthz| API
  API --> D[(PostgreSQL)]
  API --> R[(Redis)]
  API --> S[(MinIO)]
  W[Workers, Prometheus, Loki] --- D
```

| Path | Destination and behavior |
|---|---|
| `/` | Console static build with SPA fallback |
| `/api/*` | FastAPI; Caddy strips `/api`; OpenAPI and docs use the `/api` root path |
| `/ws/*` | FastAPI WebSockets; Caddy strips `/ws`, handles upgrades natively, disables buffering, and allows long-lived streams |
| `/m/*` | Expo web build under `/m/` |
| `/tiles/*` | Static files from `tiles/`; Caddy file serving supports HTTP byte ranges |
| `/media/*` | Proxied only to FastAPI; **TODO(confirm):** this checkout has no signed-media API handler yet |
| `/grafana/*` | Optional monitoring profile, guarded by Caddy Basic Auth and Grafana login |
| `/healthz` | FastAPI health check |

PostgreSQL, Redis, MinIO (including its console), Prometheus, Loki, Tempo, and workers have no host-published ports. FastAPI trusts forwarded headers only from Caddy's statically assigned `172.30.0.254`; keep that address aligned with the Compose internal network. There is no separate Keycloak/auth-admin container in this Compose stack. The repository currently has no PMTiles dataset in `tiles/`; add a licensed `.pmtiles` file there (**TODO(confirm)**).

For HTTPS, `domain` must resolve to the VM. If it is empty, OpenTofu derives an sslip.io name from the public IPv4 address. Let's Encrypt currently limits issuance to 50 certificates per registered domain (or IPv4 address) in seven days and five certificates for an exact identifier set in seven days. sslip.io is a shared DNS service, so avoid repeated issuance; see [Let's Encrypt rate limits](https://letsencrypt.org/docs/rate-limits/). HTTP-to-HTTPS redirection is intentionally not configured: the single-port deployment does not listen on port 80.

For a local, self-signed HTTPS demo, set `CADDY_TLS_MODE=internal` and `PUBLIC_PORT=443` in `.env`, then recreate the stack:

```sh
docker compose up -d --force-recreate caddy
```

The internal CA certificate is not publicly trusted. Local HTTP demo mode uses `CADDY_TLS_MODE=off` and `PUBLIC_PORT=8080`. HSTS is sent only in TLS modes.

The OCI NSG opens the configured application port only unless `app_via_tunnel_only=true`; SSH port 22 is restricted to `allowed_ssh_cidr` unless `ssh_via_tunnel_only=true`. Cloud-init installs managed iptables chains: SSH is restricted to the configured CIDR (or dropped in SSH tunnel-only mode), and Docker's `DOCKER-USER` chain allows the selected app port or drops it in app tunnel-only mode. Tunnel-only app mode binds Caddy's host port to `127.0.0.1`. **TODO(confirm):** verify behavior on the target Ubuntu image after Docker upgrades and reboot. `start.bash` currently requires SSH to verify initial provisioning and refuses `ssh_via_tunnel_only=true`; use an independent management route and a different bootstrap-verification method before enabling that option.

## 5. SSH access, application forwarding, and key rotation

1. Configure the local SSH alias and connect:

   ```sh
   bash scripts/ssh.bash
   ```

   The helper reads `public_ip`, `ssh_private_key_path`, and `ssh_alias` from OpenTofu, installs the alias under `~/.ssh/config.d/`, and pins the VM host key in the gitignored repository file `.ssh/known_hosts`. With the default `name_prefix`, the alias is `kibichi`:

   ```sh
   ssh kibichi
   ```

2. To make the entire app available only through SSH, set `app_via_tunnel_only=true` in `infra/terraform.tfvars`, apply the network change, then start the local forward:

   ```sh
   tofu -chdir=infra apply
   bash scripts/forward.bash
   ```

   The forward listens on `127.0.0.1:8443` and reaches the VM's configured Caddy port. App tunnel-only mode removes public app ingress, binds the published Caddy port to loopback, and uses Caddy's internal CA on port 443 because public TLS-ALPN validation cannot reach the closed port. Open the `app_url` output, which uses the app hostname and port 8443. For the hostname to reach the local tunnel, temporarily map it to `127.0.0.1` on the client (remove this entry when finished):

   ```sh
   APP_HOST="$(tofu -chdir=infra output -raw app_hostname)"
   printf '127.0.0.1 %s\n' "$APP_HOST" | sudo tee -a /etc/hosts
   ```

   Tunnel-only HTTPS uses a private CA; retrieve it over the SSH alias and install it only after verifying the certificate fingerprint:

   ```sh
   ssh kibichi 'cd /opt/app && docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt' > kibichi-caddy-root.crt
   openssl x509 -in kibichi-caddy-root.crt -noout -fingerprint -sha256
   sudo install -m 0644 kibichi-caddy-root.crt /usr/local/share/ca-certificates/kibichi-caddy.crt
   sudo update-ca-certificates
   ```

   Remove the local CA trust and host mapping after tunnel use. **TODO(confirm):** Windows browser trust-store instructions are not verified. OpenTofu applies the NSG change immediately, but the cloud-init host binding/firewall configuration is generated during first boot; changing tunnel mode on an existing VM requires synchronizing its `.env`, firewall service, and Compose stack before relying on the new mode.

   The backwards-compatible tunnel helper invokes the same whole-app forward:

   ```sh
   bash scripts/tunnel.bash
   ```

   `ssh_via_tunnel_only=true` removes the public SSH ingress rule too. That setting prevents `scripts/ssh.bash` and `scripts/forward.bash` from connecting unless you have an independent management route (for example OCI Console access); it is not the same as closing only the public application port.

3. To enable monitoring persistently, set `GRAFANA_ENABLED=true` and `COMPOSE_PROFILES=monitoring` in `/opt/app/.env`, then start Compose:

   ```sh
   docker compose up -d
   ```

   Open Grafana through the same app port at `/grafana/`. First use `GRAFANA_PROXY_USER` and `GRAFANA_PROXY_PASSWORD` from `/opt/app/.env` for Caddy Basic Auth, then sign in to Grafana with `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` from that file. With the profile off, Caddy returns 404 for `/grafana/*`. Prometheus and Loki are not exposed through Caddy or a host port. `scripts/tunnel.bash` delegates to the whole-app `scripts/forward.bash`; it does not expose separate Grafana or Prometheus ports.

4. To rotate the SSH key, generate a new key outside the repository and set a passphrase when prompted:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/kibichi-vm-next
   ```

   While the old key still works, configure the alias if it is not already present:

   ```sh
   bash scripts/ssh.bash --configure-only
   ```

   Then append the new public key to the VM's authorized keys through that alias:

   ```sh
   cat ~/.ssh/kibichi-vm-next.pub | ssh kibichi 'umask 077; cat >> ~/.ssh/authorized_keys'
   ```

   Test the new key before removing the old key's line from `~/.ssh/authorized_keys`:

   ```sh
   ssh -i ~/.ssh/kibichi-vm-next -o IdentitiesOnly=yes ubuntu@"$(tofu -chdir=infra output -raw public_ip)"
   ```

   Update `ssh_public_key_path` in `infra/terraform.tfvars` for future instance provisioning. **TODO(confirm):** `start.bash` uses the fixed private-key path `~/.ssh/id_ed25519` for its bootstrap SSH wait, so a custom key path is not supported by that wait.

5. If your client egress IP changes, replace the example CIDR below with your current trusted IPv4 CIDR (usually `/32`) and apply the network-rule update:

   ```sh
   tofu -chdir=infra apply -var='allowed_ssh_cidr=198.51.100.10/32'
   ```

   Never use `0.0.0.0/0` for SSH. If the VM IP changes, rerun the SSH helper to refresh the alias. If the host key changes for a known IP, verify its fingerprint through a trusted channel before removing the old pin:

   ```sh
   ssh-keygen -R "$(tofu -chdir=infra output -raw public_ip)" -f .ssh/known_hosts
   ```

## 6. Update the running application

The script's on-VM mode pulls available images and rebuilds/restarts the Compose stack from the **existing** `/opt/app` checkout; it does not fetch new Git commits. To update source, connect to the VM, replace `main` below with the configured `app_repo_branch`, then run:

```sh
git -C /opt/app fetch --depth 1 origin main
git -C /opt/app checkout -B main FETCH_HEAD
/opt/app/start.bash --on-vm
```

The on-VM script waits for running Compose healthchecks and probes `/healthz` through the configured Caddy listener. The API and documentation are also available below `/api/`.

The Compose `init` service applies the PostgreSQL schema with Alembic before the API starts. The `Database` branch contains a SQL dump, not an application migration, so it is adapted rather than imported verbatim: dispatch fields extend the existing `calls` table, `score_events` and `audit_log` remain the app's score and audit stores, and per-call transcripts use `call_transcripts` to avoid colliding with signal transcripts. Operators, evidence, and locations are added as related tables; PostGIS is enabled by the PostgreSQL image initialization.

## 7. Database and object-storage backups

1. PostgreSQL data persists in the Compose named volume `postgres_data`. From `/opt/app` on the VM, create a plain SQL dump on the VM:

   ```sh
   docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$HOME/kibichi-postgres.sql"
   ```

   Copy that file to protected storage before maintenance or destroy. The repository has no automated backup schedule or off-VM retention policy (**TODO(confirm)**).

2. Restore into a new, empty database first; this avoids overwriting the live database. The example creates `kibichi_restore` and imports the SQL file:

   ```sh
   docker compose exec -T postgres sh -c 'createdb -U "$POSTGRES_USER" kibichi_restore'
   cat "$HOME/kibichi-postgres.sql" | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d kibichi_restore'
   ```

   Verify the restored data and plan an application cutover before using it. The repository does not include a database-cutover or point-in-time recovery procedure (**TODO(confirm)**).

3. MinIO data persists in the `minio_data` volume, but no repository backup/restore command, bucket inventory, or retention policy is defined. Protecting and restoring that volume or its objects is **TODO(confirm)**; do not assume the PostgreSQL dump includes MinIO objects.

## 8. Destroy and state

Review the OpenTofu plan before destroying the managed OCI resources:

```sh
tofu -chdir=infra destroy
```

Back up PostgreSQL and MinIO data first. The local OpenTofu state is `infra/terraform.tfstate`; no remote backend is configured. State can contain sensitive values: keep it access-controlled, back it up securely, and never commit or share it. `infra/.gitignore` ignores state and tfvars files while retaining the example. OCI Object Storage is a possible remote-backend option, but setup and migration are not configured here.

## 9. Troubleshooting

| Symptom | What the repository does / next check |
|---|---|
| Out of host capacity | `start.bash` retries this error every 60 seconds, five times by default; use `./start.bash --capacity-retries 10` to allow ten retries. OCI capacity and regional availability are outside the repository's control. |
| SSH timeout after the client IP changed | The existing tfvars file is preserved, so the detected IP is not automatically substituted on later runs. Update `allowed_ssh_cidr`; verify the VM IP and host-key pin separately. |
| OS firewall blocks traffic | Confirm `PUBLIC_PORT` is accepted in the OS INPUT and `DOCKER-USER` chains and matches the OCI NSG. Cloud-init installs an idempotent rule for that one port; SSH is conditional on `ssh_via_tunnel_only`. |
| ARM64 image/build errors | The image lookup filters by the requested OCI shape and Docker installation supports `arm64` and `amd64`. Individual container dependencies still need platform support; no full ARM64 stack result is documented (TODO(confirm)). |
| Out of memory | The default VM is 2 OCPUs and 12 GiB RAM, cloud-init adds 4 GiB swap, and Compose applies per-service memory/CPU caps. Optional monitoring adds more capped services; limits are ceilings, not a guarantee that the host has enough physical memory. |
| HTTPS or certificate failure | Verify the hostname resolves to the VM, `PUBLIC_PORT=443`, and TCP 443 is permitted by both firewalls. This stack uses TLS-ALPN-01, not HTTP-01; port 80 is intentionally closed and automatic redirects are disabled. Repeated issuance can hit Let's Encrypt limits; `CADDY_TLS_MODE=internal` is a self-signed demo fallback. Tunnel-only mode also uses the internal CA. |
| WebSocket 400/502 or stuck Connecting | Confirm the browser origin matches `DOMAIN`, the client uses same-origin `/ws/v1/...`, and Caddy's `/ws/*` handler strips `/ws` before forwarding. Caddy performs the WebSocket upgrade; do not override the `Connection` or `Upgrade` headers manually. Check API and Caddy logs and ensure the `connect-src` policy permits the configured origin's WebSocket scheme. Do not use `http://` WebSockets on an HTTPS page. |
| Wrong console or mobile base path | Console assets use `VITE_BASE_PATH`; the Expo export uses `/m/`. Rebuild the console/mobile asset container after changing either build-time setting and check requests in the browser network panel. |
| Mixed content | Use relative `/api/`, `/ws/`, `/tiles/`, and `/media/` paths or the configured `PUBLIC_BASE_URL`; ensure the browser host matches `DOMAIN` because the CSP allows WebSockets only for that configured host; remove stale absolute `http://` API URLs from HTTPS builds. |
| Grafana redirect loop or 404 | Enable the `monitoring` profile, confirm `GF_SERVER_ROOT_URL` ends in `/grafana/` and `GF_SERVER_SERVE_FROM_SUB_PATH=true`, then access it through Caddy at `/grafana/`. |
| Lost OpenTofu state | State is local by default. Do not run apply/destroy against an unknown existing tenancy state; restore a trusted state backup or follow a reviewed resource-import procedure (TODO(confirm)). |

For a capacity retry, the script accepts up to 20 retries:

```sh
./start.bash --capacity-retries 10
```

To update the SSH allowlist after an IP change:

```sh
tofu -chdir=infra apply -var='allowed_ssh_cidr=YOUR_PUBLIC_IPV4/32'
```

## 10. Cost and security checklist

- `VM.Standard.A1.Flex` may fit OCI Always Free compute allocations when the tenancy, region, and quota qualify; availability is not guaranteed. Other shapes and usage beyond free allocations are paid. Boot storage, object storage, and data transfer can also cost money.
- The €100/month value is a budget target, not an OCI hard cap. The observability dashboard warns at a projected €85/month; that projection is not an invoice. Review current OCI pricing and measured usage before relying on it.
- Keep `.env`, `infra/terraform.tfvars`, SSH private keys, OCI signing keys, and `terraform.tfstate` out of Git. The repository ignores the local env/tfvars/state files, but ignored files still need local access controls and backups.
- Restrict `allowed_ssh_cidr` to trusted addresses and enable `app_via_tunnel_only` when the application should not accept public traffic. Do not enable `ssh_via_tunnel_only` without an independent management route.
- Change any local fallback credentials before exposing a deployment; cloud-init replaces variables marked `GENERATE` and selects ACME TLS on port 443.
- Keep Ubuntu security updates enabled and protect the OCI API signing key and local OpenTofu state.
