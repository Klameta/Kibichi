output "deployment_configuration" {
  description = "Non-secret settings selected for the GCP deployment."
  value = {
    project_id          = var.project_id
    region              = var.region
    zone                = var.zone
    machine_type        = var.machine_type
    boot_disk_size_gb   = var.boot_disk_size_gb
    allowed_ssh_cidr    = var.allowed_ssh_cidr
    app_repo_branch     = var.app_repo_branch
    public_port         = var.public_port
    ssh_via_tunnel_only = var.ssh_via_tunnel_only
    app_via_tunnel_only = var.app_via_tunnel_only
    name_prefix         = var.name_prefix
    domain              = var.domain
  }
}

output "instance_name" {
  description = "Name of the Compute Engine VM."
  value       = google_compute_instance.app.name
}

output "zone" {
  description = "Zone where the VM is deployed."
  value       = var.zone
}

output "public_ip" {
  description = "Reserved external IPv4 address assigned to the VM."
  value       = google_compute_address.app.address
}

output "app_hostname" {
  description = "Hostname used by Caddy; either the configured domain or an sslip.io hostname."
  value       = local.app_hostname
}

output "app_url" {
  description = "Application URL, including its configured public listener or local SSH-forward port."
  value = var.app_via_tunnel_only ? (
    "${var.public_port == 443 ? "https" : "http"}://${local.app_hostname}:8443"
    ) : (
    var.public_port == 443 ? "https://${local.app_hostname}:443" : "http://${local.app_hostname}:${var.public_port}"
  )
}

output "public_port" {
  description = "Configured public application listener port."
  value       = var.public_port
}

output "network_ingress" {
  description = "The generated network ingress allowances for direct SSH, IAP SSH, and the application listener."
  value = {
    ssh = [
      for rule in google_compute_firewall.ssh : {
        source_ranges = tolist(rule.source_ranges)
        target_tags   = tolist(rule.target_tags)
        allow = [
          for grant in rule.allow : {
            protocol = grant.protocol
            ports    = grant.ports
          }
        ]
      }
    ]
    ssh_iap = {
      source_ranges = tolist(google_compute_firewall.ssh_iap.source_ranges)
      target_tags   = tolist(google_compute_firewall.ssh_iap.target_tags)
      allow = [
        for grant in google_compute_firewall.ssh_iap.allow : {
          protocol = grant.protocol
          ports    = grant.ports
        }
      ]
    }
    application = [
      for rule in google_compute_firewall.application : {
        source_ranges = tolist(rule.source_ranges)
        target_tags   = tolist(rule.target_tags)
        allow = [
          for grant in rule.allow : {
            protocol = grant.protocol
            ports    = grant.ports
          }
        ]
      }
    ]
  }
}

output "ssh_command" {
  description = "SSH command using the configured local key; the private-key contents are not stored in state."
  value       = "ssh -i ${jsonencode(trimsuffix(pathexpand(var.ssh_public_key_path), ".pub"))} ubuntu@${google_compute_address.app.address}"
}

output "ssh_alias" {
  description = "Suggested SSH alias."
  value       = var.name_prefix
}
