# Google Cloud deployment

This guide deploys the existing Docker Compose application to one Compute Engine VM. It does not convert the stateful stack to Cloud Run or GKE: PostgreSQL/PostGIS, Redis, MinIO, workers, and Caddy remain containers on the VM so current behavior and the single-port routing model are preserved.

## 1. Prerequisites

1. Install Git, OpenTofu 1.8 or newer, the Google Cloud CLI, and OpenSSH on a Linux, macOS, or WSL workstation.
2. Use a Google Cloud project with billing enabled. The deployer needs permission to enable Compute Engine, IAM, and IAP APIs, create networks/firewall rules/addresses/instances/service accounts, and attach the service account.
3. Generate an SSH key if needed:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519
   ```

4. Install the current Google Cloud CLI authentication credentials for OpenTofu:

   ```sh
   gcloud auth login
   gcloud auth application-default login
   ```

## 2. Configure the project

1. Select the project and enable the required APIs:

   ```sh
   gcloud config set project YOUR_PROJECT_ID
   gcloud services enable compute.googleapis.com iam.googleapis.com --project=YOUR_PROJECT_ID
   ```

2. Copy the example variables file:

   ```sh
   cp infra/gcp/terraform.tfvars.example infra/gcp/terraform.tfvars
   ```

3. Edit `infra/gcp/terraform.tfvars`. Set `project_id`, a region and matching zone, and `allowed_ssh_cidr` to your trusted public IPv4 CIDR (usually `/32`). The defaults request an `e2-standard-4` VM with 4 vCPUs and 16 GiB RAM plus a 100 GiB balanced persistent boot disk. Use a custom `domain` only after its DNS A record points to the reserved address; otherwise the deployment derives an sslip.io hostname.

## 3. Provision and start

Run OpenTofu from the repository root:

```sh
tofu -chdir=infra/gcp init
tofu -chdir=infra/gcp plan
tofu -chdir=infra/gcp apply
```

The configuration enables the Compute Engine, IAM, and IAP APIs, creates a dedicated VPC/subnet, reserves one external IPv4 address, and opens only the configured application port plus restricted direct SSH and IAP TCP forwarding on port 22. The IAP rule allows Google's `35.235.240.0/20` range only to the VM's SSH tag. The instance uses Ubuntu 24.04, Shielded VM features, and a dedicated service account with no project roles and no OAuth scopes. It installs Docker, configures persistent host firewall rules, generates values marked `GENERATE` in `.env.example`, and starts the Compose stack. Startup metadata contains deployment settings and the public repository URL, not generated application secrets.

After apply, print the outputs:

```sh
tofu -chdir=infra/gcp output app_url
tofu -chdir=infra/gcp output ssh_command
```

Use the SSH command output to inspect bootstrap progress. The startup script writes `/var/log/kibichi-bootstrap.log` and creates `/var/lib/kibichi-bootstrap.done` only after the Compose healthchecks and `/healthz` probe succeed:

```sh
ssh -i ~/.ssh/id_ed25519 ubuntu@PUBLIC_IP 'sudo tail -n 100 /var/log/kibichi-bootstrap.log; sudo test -f /var/lib/kibichi-bootstrap.done'
```

If a custom domain is configured, create or update its DNS A record to the `public_ip` output. The default cloud mode uses Caddy HTTPS on TCP 443 with TLS-ALPN-01; port 80 is not opened. `public_port=8080` is an HTTP demo mode and is not suitable for public production use.

## 4. Network and tunnel modes

```mermaid
flowchart LR
  B[Browser] -->|TCP 443 or configured app port| FW[GCP VPC firewall]
  FW --> C[Caddy on one VM port]
  C -->|/| UI[Console]
  C -->|/api/* and /ws/*| API[FastAPI]
  C -->|/m/* and /tiles/*| STATIC[Static assets]
  C --> D[(PostgreSQL/PostGIS)]
  C --> R[(Redis)]
  C --> M[(MinIO)]
  API --> W[Voice and geo workers]
```

`google_compute_firewall.application` allows only `public_port` (443 by default). Direct SSH is restricted to the configured client CIDR; IAP TCP forwarding is separately restricted to Google's `35.235.240.0/20` range and the VM's SSH tag. No direct ingress is created for PostgreSQL, Redis, MinIO, Prometheus, Loki, Grafana, or the workers. Keep SSH ingress restricted; do not use `0.0.0.0/0`.

To connect without relying on a fixed client IP, select **Connect using IAP** in the Console's SSH menu, or run:

```sh
gcloud compute ssh kibichi-app --project=PROJECT_ID --zone=ZONE --tunnel-through-iap
```

The Google account must have `roles/iap.tunnelResourceAccessor` or equivalent IAP tunnel permissions. Setting `ssh_via_tunnel_only=true` removes direct client-CIDR SSH while retaining this IAP path.

For app tunnel-only mode, set `app_via_tunnel_only=true` while leaving SSH ingress enabled for your restricted CIDR. Apply the change, then start a local forward:

```sh
tofu -chdir=infra/gcp apply
ssh -N -L 8443:127.0.0.1:443 ubuntu@PUBLIC_IP
```

The app's public firewall rule is removed and Caddy binds to loopback. Add the `app_hostname` output to the client hosts file pointing at `127.0.0.1`, and trust Caddy's private root certificate only after verifying its fingerprint. `ssh_via_tunnel_only=true` removes public SSH ingress too; this configuration requires a separately configured management path and is not bootstrapped by this guide.

For example, map the reported hostname locally while the SSH tunnel is running:

```sh
APP_HOST="$(tofu -chdir=infra/gcp output -raw app_hostname)"
printf '127.0.0.1 %s\n' "$APP_HOST" | sudo tee -a /etc/hosts
```

## 5. Updating the application

Update the configured branch and rebuild the Compose stack over SSH:

```sh
ssh -i ~/.ssh/id_ed25519 ubuntu@PUBLIC_IP 'git -C /opt/app fetch --depth 1 origin github-from-claude && git -C /opt/app checkout -B github-from-claude FETCH_HEAD && sudo /opt/app/start.bash --on-vm'
```

Replace `github-from-claude` with `app_repo_branch` if it differs. The update command rebuilds/restarts the Compose services while preserving named volumes.

## 6. Data, state, and destroy

PostgreSQL and MinIO data are stored in Compose named volumes on the VM's boot disk. The boot disk is configured to be deleted with the VM. Back up the database and object storage before replacing or destroying the VM; see the backup procedures in [infrastructure.md](infrastructure.md#7-database-and-object-storage-backups). No automated off-VM backup or restore process is configured.

OpenTofu state is local under `infra/gcp/terraform.tfstate`; it is ignored by Git but is not encrypted or remotely backed up by this repository. Store state in access-controlled storage and protect backups.

Review the destroy plan before removing the VM, reserved IP, network, and firewall rules:

```sh
tofu -chdir=infra/gcp destroy
```

## 7. Cost and operational limits

The default `e2-standard-4`, 100 GiB balanced disk, reserved external IPv4 address, network egress, and any monitoring services are billable; costs vary by region and usage. The repository does not create a billing budget or enforce a monthly spending cap. Check the Google Cloud Pricing Calculator for the selected region and set a project billing budget/alerts before applying. Do not assume the OCI 100 EUR/month estimate applies to GCP.

The VM's service account has no assigned Google Cloud roles, and the startup script does not read cloud secrets from Secret Manager. Application secrets are generated into `/opt/app/.env` on the VM with mode `0600`; secure VM access and disk backups accordingly.
