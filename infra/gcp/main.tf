locals {
  app_tag      = "${var.name_prefix}-app"
  app_hostname = var.domain != "" ? var.domain : "${replace(google_compute_address.app.address, ".", "-")}.sslip.io"
}

resource "google_project_service" "compute" {
  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "iam" {
  project            = var.project_id
  service            = "iam.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "iap" {
  project            = var.project_id
  service            = "iap.googleapis.com"
  disable_on_destroy = false
}

resource "google_compute_network" "app" {
  project                 = var.project_id
  name                    = "${var.name_prefix}-network"
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
  depends_on              = [google_project_service.compute]
}

resource "google_compute_subnetwork" "app" {
  project       = var.project_id
  name          = "${var.name_prefix}-subnet"
  region        = var.region
  network       = google_compute_network.app.id
  ip_cidr_range = "10.40.0.0/24"
}

resource "google_compute_firewall" "ssh" {
  count = var.ssh_via_tunnel_only ? 0 : 1

  project       = var.project_id
  name          = "${var.name_prefix}-allow-restricted-ssh"
  network       = google_compute_network.app.name
  direction     = "INGRESS"
  source_ranges = [var.allowed_ssh_cidr]
  target_tags   = [local.app_tag]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

resource "google_compute_firewall" "ssh_iap" {
  project       = var.project_id
  name          = "${var.name_prefix}-allow-ssh-iap"
  network       = google_compute_network.app.name
  direction     = "INGRESS"
  source_ranges = ["35.235.240.0/20"]
  target_tags   = [local.app_tag]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  depends_on = [google_project_service.iap]
}

resource "google_compute_firewall" "application" {
  count = var.app_via_tunnel_only ? 0 : 1

  project       = var.project_id
  name          = "${var.name_prefix}-allow-app-port"
  network       = google_compute_network.app.name
  direction     = "INGRESS"
  source_ranges = ["0.0.0.0/0"]
  target_tags   = [local.app_tag]

  allow {
    protocol = "tcp"
    ports    = [tostring(var.public_port)]
  }
}

resource "google_compute_address" "app" {
  project = var.project_id
  name    = "${var.name_prefix}-public-ip"
  region  = var.region
}

resource "google_service_account" "vm" {
  project      = var.project_id
  account_id   = "${var.name_prefix}-vm"
  display_name = "Kibichi VM with no Google API permissions"
  depends_on   = [google_project_service.iam]
}

#trivy:ignore:AVD-GCP-0031 -- The public address is required for the single Caddy ingress port; VPC ingress is limited to that port and restricted SSH.
resource "google_compute_instance" "app" {
  project                   = var.project_id
  name                      = "${var.name_prefix}-app"
  zone                      = var.zone
  machine_type              = var.machine_type
  tags                      = [local.app_tag]
  allow_stopping_for_update = true
  deletion_protection       = false

  boot_disk {
    auto_delete = true

    initialize_params {
      image = "projects/ubuntu-os-cloud/global/images/family/ubuntu-2404-lts-amd64"
      size  = var.boot_disk_size_gb
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.app.id

    access_config {
      nat_ip = google_compute_address.app.address
    }
  }

  metadata = {
    block-project-ssh-keys = "TRUE"
    ssh-keys               = "ubuntu:${trimspace(file(pathexpand(var.ssh_public_key_path)))}"
  }

  metadata_startup_script = templatefile("${path.module}/templates/startup-script.sh.tftpl", {
    repo_url            = var.app_repo_url
    repo_branch         = var.app_repo_branch
    domain              = local.app_hostname
    public_port         = var.public_port
    ssh_via_tunnel_only = var.ssh_via_tunnel_only
    app_via_tunnel_only = var.app_via_tunnel_only
    allowed_ssh_cidr    = var.allowed_ssh_cidr
  })

  service_account {
    email  = google_service_account.vm.email
    scopes = []
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  scheduling {
    automatic_restart   = true
    on_host_maintenance = "MIGRATE"
    preemptible         = false
  }

  depends_on = [
    google_project_service.compute,
    google_project_service.iap,
    google_compute_firewall.ssh,
    google_compute_firewall.ssh_iap,
    google_compute_firewall.application,
  ]
}
