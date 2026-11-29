output "deployment_configuration" {
  description = "Non-secret input settings selected for the deployment."
  value = {
    compartment_ocid          = var.compartment_ocid
    region                    = var.region
    availability_domain_index = var.availability_domain_index
    shape                     = var.shape
    ocpus                     = var.ocpus
    memory_gb                 = var.memory_gb
    boot_volume_gb            = var.boot_volume_gb
    allowed_ssh_cidr          = var.allowed_ssh_cidr
    app_repo_branch           = var.app_repo_branch
    public_port               = var.public_port
    ssh_via_tunnel_only       = var.ssh_via_tunnel_only
    app_via_tunnel_only       = var.app_via_tunnel_only
    name_prefix               = var.name_prefix
    domain                    = var.domain
  }
}

locals {
  app_hostname = var.domain != "" ? var.domain : "${replace(oci_core_instance.app.public_ip, ".", "-")}.sslip.io"
}

output "instance_id" {
  description = "OCID of the created compute instance."
  value       = oci_core_instance.app.id
}

output "public_ip" {
  description = "Public IPv4 address assigned to the instance's primary VNIC."
  value       = oci_core_instance.app.public_ip
}

output "app_url" {
  description = "Application URL, including its configured single public listener port."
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

output "app_hostname" {
  description = "Public hostname used by Caddy for automatic HTTPS."
  value       = local.app_hostname
}

output "ssh_command" {
  description = "SSH command for connecting to the Ubuntu instance."
  value       = "ssh -i ${jsonencode(trimsuffix(pathexpand(var.ssh_public_key_path), ".pub"))} ubuntu@${oci_core_instance.app.public_ip}"
}

output "ssh_private_key_path" {
  description = "Local path to the SSH private key corresponding to ssh_public_key_path; the key contents are never stored in OpenTofu state."
  value       = trimsuffix(pathexpand(var.ssh_public_key_path), ".pub")
}

output "ssh_alias" {
  description = "SSH host alias used by the helper scripts."
  value       = var.name_prefix
}
