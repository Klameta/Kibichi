# OCI infrastructure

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

## 4. HTTPS and ports

Caddy redirects HTTP to HTTPS, serves HSTS, and uses Let's Encrypt ACME on the VM. The default hostname is derived from the VM's public IPv4 address using sslip.io; a custom `domain` must resolve to that address. Let's Encrypt currently limits issuance to 50 certificates per registered domain (or IPv4 address) in seven days and five certificates for an exact identifier set in seven days. These limits are global. The sslip.io hostname depends on that public DNS service and shares limits with other sslip.io users. See the [Let's Encrypt rate limits](https://letsencrypt.org/docs/rate-limits/) before repeated issuance.

For a demo or temporary ACME failure, set `CADDY_TLS_ISSUER=internal` in `/opt/app/.env` and recreate Caddy:

```sh
cd /opt/app && docker compose up -d --force-recreate caddy
```

This uses Caddy's local internal CA, not a publicly trusted certificate. Trust the CA on demo clients if required. Because HSTS remains enabled, browsers may not offer a bypass for the certificate warning. Set the issuer back to `acme` and recreate Caddy when public issuance is available again.

The OCI NSG allows TCP 22 only from `allowed_ssh_cidr`, allows TCP 80/443 publicly, and allows TCP 8080 publicly only when `expose_demo_port=true`. Compose publishes Caddy on 80, 443, and 8080; the NSG keeps 8080 closed by default. Optional Grafana and Prometheus ports bind to VM loopback and are reached through the SSH tunnel. The cloud-init script inserts persistent INPUT-chain accepts for 22/80/443, but Docker-published traffic can traverse Docker forwarding chains instead; the INPUT rules alone do not prove the host firewall permits web traffic (**TODO(confirm):** tested host-firewall recovery procedure).

## 5. SSH access, tunnels, and key rotation

1. Configure the local SSH alias and connect:

   ```sh
   bash scripts/ssh.bash
   ```

   The helper reads `public_ip`, `ssh_private_key_path`, and `ssh_alias` from OpenTofu, installs the alias under `~/.ssh/config.d/`, and pins the VM host key in the gitignored repository file `.ssh/known_hosts`. With the default `name_prefix`, the alias is `kibichi`:

   ```sh
   ssh kibichi
   ```

2. To enable monitoring on the VM, run this from `/opt/app` after connecting:

   ```sh
   docker compose --profile monitoring up -d
   ```

   Then start the local tunnels:

   ```sh
   bash scripts/tunnel.bash
   ```

   Open Grafana at `http://localhost:3000` and Prometheus at `http://localhost:9090`. The tunnel process stays in the foreground; stop it with Ctrl-C. The Grafana username is `GRAFANA_ADMIN_USER` (default `admin`); the password is the generated `GRAFANA_ADMIN_PASSWORD` in `/opt/app/.env`. No application login account is seeded.

3. To rotate the SSH key, generate a new key outside the repository and set a passphrase when prompted:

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

4. If your client egress IP changes, replace the example CIDR below with your current trusted IPv4 CIDR (usually `/32`) and apply the network-rule update:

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

The on-VM script waits for running Compose healthchecks and probes `/healthz`. Its `curl --fail` probe does not follow redirects, so an HTTP redirect can be reported as a successful probe without confirming the final HTTPS response (**TODO(confirm):** make the probe validate the final application response).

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
| Out of host capacity | `start.bash` retries this error every 60 seconds, five times by default; OCI capacity and regional availability are outside the repository's control. |
| SSH timeout after the client IP changed | The existing tfvars file is preserved, so the detected IP is not automatically substituted on later runs. Update `allowed_ssh_cidr`; verify the VM IP and host-key pin separately. |
| OS firewall blocks traffic | The NSG and OS firewall are separate. Cloud-init adds INPUT accepts for 22/80/443, while Docker-published web ports may use forwarding chains. Verify both policies; automated recovery is TODO(confirm). |
| ARM64 image/build errors | The image lookup filters by the requested OCI shape and Docker installation supports `arm64` and `amd64`. Individual container dependencies still need platform support; no full ARM64 stack result is documented (TODO(confirm)). |
| Out of memory | The default VM is 2 OCPUs and 12 GiB RAM, cloud-init adds 4 GiB swap, and Compose applies per-service memory/CPU caps. Optional monitoring adds more capped services; limits are ceilings, not a guarantee that the host has enough physical memory. |
| HTTPS or certificate failure | Verify the hostname resolves to the VM and inbound 80/443 are permitted. Repeated issuance can hit the global Let's Encrypt limits; the internal Caddy issuer is only a demo fallback and is not publicly trusted. |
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
- Restrict `allowed_ssh_cidr` to trusted addresses, keep ports 3000/9090 behind the SSH tunnel, and do not enable `expose_demo_port` unless intentionally required.
- Change any local fallback credentials before exposing a deployment; cloud-init replaces variables marked `GENERATE` and sets the VM's Caddy issuer to ACME.
- Keep Ubuntu security updates enabled and protect the OCI API signing key and local OpenTofu state.
