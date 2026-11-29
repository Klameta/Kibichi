data "oci_identity_availability_domains" "regional" {
  compartment_id = var.compartment_ocid
}

# The shape filter returns compatible platform images; A1 Flex resolves to aarch64 images.
data "oci_core_images" "ubuntu_2404" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = var.shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
  state                    = "AVAILABLE"
}

resource "oci_core_instance" "app" {
  availability_domain = data.oci_identity_availability_domains.regional.availability_domains[var.availability_domain_index].name
  compartment_id      = var.compartment_ocid
  display_name        = "${var.name_prefix}-instance"
  shape               = var.shape

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_gb
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu_2404.images[0].id
    boot_volume_size_in_gbs = var.boot_volume_gb
  }

  create_vnic_details {
    assign_public_ip = true
    nsg_ids          = [oci_core_network_security_group.application.id]
    subnet_id        = oci_core_subnet.public.id
  }

  metadata = {
    ssh_authorized_keys = file(pathexpand(var.ssh_public_key_path))
    user_data = base64encode(templatefile("${path.module}/templates/cloud-init.yaml.tftpl", {
      repo_url            = var.app_repo_url
      repo_branch         = var.app_repo_branch
      admin_user          = "ubuntu"
      domain              = var.domain
      public_port         = var.public_port
      ssh_via_tunnel_only = var.ssh_via_tunnel_only
      app_via_tunnel_only = var.app_via_tunnel_only
      allowed_ssh_cidr    = var.allowed_ssh_cidr
    }))
  }

  agent_config {
    is_management_disabled = false
    is_monitoring_disabled = false

    # Oracle currently lists Vulnerability Scanning as no-cost for OCI customers.
    plugins_config {
      desired_state = "ENABLED"
      name          = "Vulnerability Scanning"
    }

    # Oracle lists OS Management Hub as free for OCI instances.
    plugins_config {
      desired_state = "ENABLED"
      name          = "OS Management Hub Agent"
    }
  }

  lifecycle {
    ignore_changes = [source_details[0].source_id]
  }
}
