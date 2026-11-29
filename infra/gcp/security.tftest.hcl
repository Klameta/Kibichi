mock_provider "google" {
  mock_resource "google_compute_address" {
    defaults = {
      address = "203.0.113.42"
    }
  }
}

variables {
  project_id          = "kibichi-test-123"
  allowed_ssh_cidr    = "198.51.100.10/32"
  ssh_public_key_path = "../tests/fixtures/ssh_test.pub"
}

run "ssh_ingress_is_restricted" {
  command = plan

  assert {
    condition     = length(output.network_ingress.ssh) == 1 && output.network_ingress.ssh[0].source_ranges[0] == "198.51.100.10/32"
    error_message = "SSH must be limited to the configured trusted CIDR."
  }

  assert {
    condition     = output.network_ingress.ssh[0].allow[0].ports[0] == "22"
    error_message = "The SSH ingress rule must expose only TCP 22."
  }

  assert {
    condition     = contains(output.network_ingress.ssh[0].target_tags, "kibichi-app")
    error_message = "The restricted SSH firewall rule must target the application VM."
  }
}

run "application_ingress_uses_only_the_configured_port" {
  command = plan

  assert {
    condition     = length(output.network_ingress.application) == 1 && output.network_ingress.application[0].allow[0].ports[0] == "443"
    error_message = "Only the configured application TCP port may be open publicly."
  }

  assert {
    condition     = contains(output.network_ingress.application[0].target_tags, "kibichi-app")
    error_message = "The application firewall rule must target the application VM."
  }
}

run "tunnel_only_modes_remove_public_ingress" {
  command = plan

  variables {
    ssh_via_tunnel_only = true
    app_via_tunnel_only = true
  }

  assert {
    condition     = length(output.network_ingress.ssh) == 0 && length(output.network_ingress.application) == 0
    error_message = "Tunnel-only modes must omit both public SSH and application firewall rules."
  }

  assert {
    condition     = output.app_url == "https://203-0-113-42.sslip.io:8443"
    error_message = "Tunnel-only output must point at the local forwarded port."
  }
}

run "http_demo_url_includes_its_port" {
  command = plan

  variables {
    public_port = 8080
  }

  assert {
    condition     = output.app_url == "http://203-0-113-42.sslip.io:8080"
    error_message = "The HTTP demo URL must include port 8080."
  }

  assert {
    condition     = output.network_ingress.application[0].allow[0].ports[0] == "8080"
    error_message = "The HTTP demo firewall rule must use port 8080."
  }
}

run "reject_unrestricted_ssh_cidr" {
  command = plan

  variables {
    allowed_ssh_cidr = "0.0.0.0/0"
  }

  expect_failures = [var.allowed_ssh_cidr]
}
