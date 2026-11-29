mock_provider "oci" {
  mock_data "oci_identity_availability_domains" {
    defaults = {
      availability_domains = [
        {
          compartment_id = "ocid1.compartment.oc1..test"
          id             = "ocid1.availabilitydomain.test"
          name           = "test-ad-1"
        }
      ]
    }
  }

  mock_data "oci_core_images" {
    defaults = {
      images = [
        {
          agent_features           = []
          base_image_id            = ""
          billable_size_in_gbs     = "1"
          compartment_id           = "ocid1.compartment.oc1..test"
          create_image_allowed     = false
          defined_tags             = {}
          display_name             = "Mock Ubuntu image"
          freeform_tags            = {}
          id                       = "ocid1.image.test"
          image_source_details     = []
          instance_id              = ""
          launch_mode              = "PARAVIRTUALIZED"
          launch_options           = []
          listing_type             = "NONE"
          operating_system         = "Canonical Ubuntu"
          operating_system_version = "24.04"
          size_in_mbs              = "10240"
          state                    = "AVAILABLE"
          time_created             = "2026-01-01T00:00:00Z"
        }
      ]
    }
  }

  mock_resource "oci_core_instance" {
    defaults = {
      public_ip = "203.0.113.42"
    }
  }
}

variables {
  compartment_ocid          = "ocid1.compartment.oc1..test"
  region                    = "us-ashburn-1"
  availability_domain_index = 0
  allowed_ssh_cidr          = "198.51.100.10/32"
  ssh_public_key_path       = "tests/fixtures/ssh_test.pub"
  app_repo_url              = "https://example.com/kibichi.git"
  app_repo_branch           = "main"
  name_prefix               = "kibichi-test"
}

run "ssh_rule_uses_a_restricted_cidr" {
  command = plan

  assert {
    condition     = length(oci_core_network_security_group_security_rule.ssh) == 1 && oci_core_network_security_group_security_rule.ssh[0].source == var.allowed_ssh_cidr && oci_core_network_security_group_security_rule.ssh[0].source != "0.0.0.0/0"
    error_message = "The SSH ingress rule must use the configured restricted CIDR, never 0.0.0.0/0."
  }
}

run "application_ingress_uses_only_the_configured_port" {
  command = plan

  assert {
    condition     = length(oci_core_network_security_group_security_rule.application) == 1 && oci_core_network_security_group_security_rule.application[0].tcp_options[0].destination_port_range[0].min == var.public_port && oci_core_network_security_group_security_rule.application[0].tcp_options[0].destination_port_range[0].max == var.public_port
    error_message = "Only the configured public application port may be open for application traffic."
  }
}

run "tunnel_only_mode_omits_public_ssh_rule" {
  command = plan

  variables {
    ssh_via_tunnel_only = true
  }

  assert {
    condition     = length(oci_core_network_security_group_security_rule.ssh) == 0
    error_message = "Tunnel-only SSH mode must not create a public SSH ingress rule."
  }
}

run "reject_unrestricted_ssh_cidr" {
  command = plan

  variables {
    allowed_ssh_cidr = "0.0.0.0/0"
  }

  expect_failures = [var.allowed_ssh_cidr]
}

run "instance_has_one_public_vnic" {
  command = plan

  assert {
    condition     = length(oci_core_instance.app.create_vnic_details) == 1 && oci_core_instance.app.create_vnic_details[0].assign_public_ip && oci_core_instance.app.public_ip == "203.0.113.42"
    error_message = "The instance must have exactly one VNIC with one assigned public IP."
  }
}

run "app_url_uses_sslip_hostname_by_default" {
  command = plan

  assert {
    condition     = output.app_url == "https://203-0-113-42.sslip.io:443"
    error_message = "The default application URL must use HTTPS and an sslip.io hostname derived from the VM public IP."
  }
}

run "app_url_uses_configured_domain" {
  command = plan

  variables {
    domain = "app.example.org"
  }

  assert {
    condition     = output.app_url == "https://app.example.org:443"
    error_message = "The application URL must use the configured public domain over HTTPS."
  }
}

run "http_demo_url_includes_its_port" {
  command = plan

  variables {
    public_port = 8080
  }

  assert {
    condition     = output.app_url == "http://203-0-113-42.sslip.io:8080"
    error_message = "The HTTP demo URL must use the configured non-HTTPS port."
  }
}

run "application_tunnel_mode_removes_public_ingress" {
  command = plan

  variables {
    app_via_tunnel_only = true
  }

  assert {
    condition     = length(oci_core_network_security_group_security_rule.application) == 0 && output.app_url == "https://203-0-113-42.sslip.io:8443"
    error_message = "Application tunnel-only mode must close public ingress and print the forwarded hostname and port."
  }

  assert {
    condition = (
      strcontains(base64decode(oci_core_instance.app.metadata.user_data), "APP_VIA_TUNNEL_ONLY") &&
      strcontains(base64decode(oci_core_instance.app.metadata.user_data), "KIBICHI-DOCKER-USER") &&
      strcontains(base64decode(oci_core_instance.app.metadata.user_data), "KIBICHI-INPUT") &&
      strcontains(base64decode(oci_core_instance.app.metadata.user_data), "ALLOWED_SSH_CIDR") &&
      strcontains(base64decode(oci_core_instance.app.metadata.user_data), "127.0.0.1")
    )
    error_message = "Cloud-init must configure loopback-only Caddy binding and a tunnel-only Docker firewall rule."
  }
}

run "domain_rejects_ip_addresses" {
  command = plan

  variables {
    domain = "203.0.113.42"
  }

  expect_failures = [var.domain]
}
