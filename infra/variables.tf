variable "oci_profile" {
  description = "Profile name in the standard ~/.oci/config file used to authenticate the OCI provider."
  type        = string
  default     = "DEFAULT"

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]+$", var.oci_profile))
    error_message = "oci_profile must contain only letters, numbers, underscores, and hyphens."
  }
}

variable "compartment_ocid" {
  description = "OCID of the OCI compartment where infrastructure will be created."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.compartment\\.[A-Za-z0-9._-]+$", var.compartment_ocid))
    error_message = "compartment_ocid must be a compartment OCID."
  }
}

variable "region" {
  description = "OCI region identifier, for example us-ashburn-1."
  type        = string

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z0-9-]+-[0-9]+$", var.region))
    error_message = "region must use OCI's lowercase region identifier format, such as us-ashburn-1."
  }
}

variable "availability_domain_index" {
  description = "Non-negative index used by the deployment configuration to select an availability domain in the selected region."
  type        = number

  validation {
    condition     = var.availability_domain_index >= 0 && var.availability_domain_index == floor(var.availability_domain_index)
    error_message = "availability_domain_index must be a non-negative whole number."
  }
}

variable "shape" {
  description = "OCI compute shape to use for the application instance."
  type        = string
  default     = "VM.Standard.A1.Flex"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9._-]*$", var.shape))
    error_message = "shape must be a non-empty OCI shape identifier."
  }
}

variable "ocpus" {
  description = "Number of OCPUs requested for the instance shape."
  type        = number
  default     = 2

  validation {
    condition     = var.ocpus >= 1 && var.ocpus == floor(var.ocpus)
    error_message = "ocpus must be a positive whole number."
  }
}

variable "memory_gb" {
  description = "Instance memory in gigabytes."
  type        = number
  default     = 12

  validation {
    condition     = var.memory_gb >= 1 && var.memory_gb == floor(var.memory_gb)
    error_message = "memory_gb must be a positive whole number."
  }
}

variable "boot_volume_gb" {
  description = "Boot volume size in gigabytes."
  type        = number
  default     = 100

  validation {
    condition     = var.boot_volume_gb >= 1 && var.boot_volume_gb == floor(var.boot_volume_gb)
    error_message = "boot_volume_gb must be a positive whole number."
  }
}

variable "ssh_public_key_path" {
  description = "Local path to the SSH public key installed for instance access; the private key is never read or stored."
  type        = string
  default     = "~/.ssh/id_ed25519.pub"

  validation {
    condition     = length(trimspace(var.ssh_public_key_path)) > 0 && endswith(var.ssh_public_key_path, ".pub")
    error_message = "ssh_public_key_path must be non-empty and end in .pub so its matching private-key path can be derived."
  }
}

variable "allowed_ssh_cidr" {
  description = "Specific IPv4 CIDR range permitted to connect over SSH; unrestricted /0 ranges are not allowed."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.allowed_ssh_cidr)) ? cidrnetmask(var.allowed_ssh_cidr) != "0.0.0.0" : false
    error_message = "allowed_ssh_cidr must be a valid IPv4 CIDR and must not allow all IPv4 addresses (0.0.0.0/0)."
  }
}

variable "public_port" {
  description = "The single public application listener port. Use 443 for HTTPS/ACME or 8080 for an HTTP demo."
  type        = number

  default = 443

  validation {
    condition     = var.public_port == 443 || var.public_port == 8080
    error_message = "public_port must be 443 (HTTPS) or 8080 (HTTP demo)."
  }
}

variable "ssh_via_tunnel_only" {
  description = "When true, omit the cloud SSH ingress rule; SSH must then be provided by a private network or separate access path."
  type        = bool
  default     = false

  validation {
    condition     = var.ssh_via_tunnel_only != null
    error_message = "ssh_via_tunnel_only must be true or false."
  }
}

variable "app_via_tunnel_only" {
  description = "When true, omit the public application-port ingress rule and use scripts/forward.bash through an existing SSH path."
  type        = bool
  default     = false

  validation {
    condition     = var.app_via_tunnel_only != null
    error_message = "app_via_tunnel_only must be true or false."
  }
}

variable "app_repo_url" {
  description = "Public HTTPS Git URL without embedded credentials; it is rendered into instance user-data."
  type        = string

  validation {
    condition     = can(regex("^https://[^/@?#]+/[^@[:space:]?#]+$", var.app_repo_url))
    error_message = "app_repo_url must be a public HTTPS Git URL without embedded credentials, query strings, or fragments."
  }
}

variable "app_repo_branch" {
  description = "Git branch to deploy from the application repository."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9._/-]*$", var.app_repo_branch))
    error_message = "app_repo_branch must be a simple Git branch name without whitespace or shell metacharacters."
  }
}

variable "name_prefix" {
  description = "Short prefix used when naming OCI resources."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9-]*$", var.name_prefix))
    error_message = "name_prefix must start with a letter or number and contain only letters, numbers, or hyphens."
  }
}

variable "domain" {
  description = "Optional public DNS hostname for Caddy TLS; empty uses an sslip.io hostname derived from the VM public IPv4 address."
  type        = string
  default     = ""

  validation {
    condition     = var.domain == "" || (can(regex("^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.)+[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$", var.domain)) && !can(cidrhost("${var.domain}/32", 0)))
    error_message = "domain must be empty or a DNS hostname (not an IP address) with labels of 1-63 letters, digits, or interior hyphens."
  }
}
