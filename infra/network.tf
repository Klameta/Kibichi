resource "oci_core_vcn" "main" {
  compartment_id = var.compartment_ocid
  cidr_block     = "10.0.0.0/16"
  display_name   = "${var.name_prefix}-vcn"
  dns_label      = "kibichi"
}

resource "oci_core_internet_gateway" "main" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.name_prefix}-internet-gateway"
  vcn_id         = oci_core_vcn.main.id
  enabled        = true
}

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.name_prefix}-public-route-table"
  vcn_id         = oci_core_vcn.main.id

  route_rules {
    # Send public subnet traffic for non-VCN destinations through the internet gateway.
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.main.id
  }
}

resource "oci_core_security_list" "public_subnet" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.name_prefix}-public-security-list"
  vcn_id         = oci_core_vcn.main.id

  # OCI requires a subnet to use at least one security list. This custom list replaces the
  # default list and mirrors only the requested outbound allowance; inbound app ports live in the NSG.
  egress_security_rules {
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "all"
    stateless        = false
  }
}

resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_ocid
  cidr_block                 = "10.0.1.0/24"
  display_name               = "${var.name_prefix}-public-subnet"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.public_subnet.id]
  vcn_id                     = oci_core_vcn.main.id
}

resource "oci_core_network_security_group" "application" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.name_prefix}-application-nsg"
  vcn_id         = oci_core_vcn.main.id

  lifecycle {
    precondition {
      condition     = can(cidrnetmask(var.allowed_ssh_cidr)) ? cidrnetmask(var.allowed_ssh_cidr) != "0.0.0.0" : false
      error_message = "allowed_ssh_cidr must be a valid specific IPv4 CIDR; 0.0.0.0/0 is not allowed for SSH."
    }
  }
}

# Allow TCP 22 only from the operator's explicitly configured trusted IPv4 CIDR.
resource "oci_core_network_security_group_security_rule" "ssh" {
  count = var.ssh_via_tunnel_only ? 0 : 1

  description               = "Allow SSH only from the configured trusted CIDR."
  direction                 = "INGRESS"
  network_security_group_id = oci_core_network_security_group.application.id
  protocol                  = "6"
  source                    = var.allowed_ssh_cidr
  source_type               = "CIDR_BLOCK"
  stateless                 = false

  tcp_options {
    destination_port_range {
      max = 22
      min = 22
    }
  }
}

# Allow public access on exactly the configured application listener port.
resource "oci_core_network_security_group_security_rule" "application" {
  count = var.app_via_tunnel_only ? 0 : 1

  description               = "Allow public traffic only on the configured application port."
  direction                 = "INGRESS"
  network_security_group_id = oci_core_network_security_group.application.id
  protocol                  = "6"
  source                    = "0.0.0.0/0"
  source_type               = "CIDR_BLOCK"
  stateless                 = false

  tcp_options {
    destination_port_range {
      max = var.public_port
      min = var.public_port
    }
  }
}

# Allow application VNICs to initiate outbound connections to any IPv4 destination.
resource "oci_core_network_security_group_security_rule" "egress" {
  description               = "Allow all outbound traffic from application VNICs."
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
  direction                 = "EGRESS"
  network_security_group_id = oci_core_network_security_group.application.id
  protocol                  = "all"
  stateless                 = false
}
