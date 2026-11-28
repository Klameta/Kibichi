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
    condition     = oci_core_network_security_group_security_rule.ssh.source == var.allowed_ssh_cidr && oci_core_network_security_group_security_rule.ssh.source != "0.0.0.0/0"
    error_message = "The SSH ingress rule must use the configured restricted CIDR, never 0.0.0.0/0."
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
    condition     = output.app_url == "https://203-0-113-42.sslip.io"
    error_message = "The default application URL must use HTTPS and an sslip.io hostname derived from the VM public IP."
  }
}

run "app_url_uses_configured_domain" {
  command = plan

  variables {
    domain = "app.example.org"
  }

  assert {
    condition     = output.app_url == "https://app.example.org"
    error_message = "The application URL must use the configured public domain over HTTPS."
  }
}

run "domain_rejects_ip_addresses" {
  command = plan

  variables {
    domain = "203.0.113.42"
  }

  expect_failures = [var.domain]
}
