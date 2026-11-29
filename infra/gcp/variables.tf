variable "project_id" {
  description = "Google Cloud project ID with billing enabled."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project ID."
  }
}

variable "region" {
  description = "Google Cloud region for the subnet and reserved public IPv4 address."
  type        = string
  default     = "us-central1"

  validation {
    condition     = can(regex("^[a-z0-9-]+[0-9]$", var.region))
    error_message = "region must be a Google Cloud region identifier, such as us-central1."
  }
}

variable "zone" {
  description = "Compute Engine zone for the VM; it must belong to region."
  type        = string
  default     = "us-central1-a"

  validation {
    condition     = startswith(var.zone, "${var.region}-")
    error_message = "zone must belong to the configured region."
  }
}

variable "machine_type" {
  description = "Compute Engine machine type; e2-standard-4 provides 4 vCPUs and 16 GiB RAM."
  type        = string
  default     = "e2-standard-4"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]+$", var.machine_type))
    error_message = "machine_type must be a valid-looking Compute Engine machine type."
  }
}

variable "boot_disk_size_gb" {
  description = "Boot disk capacity in GiB. Compose named volumes and application data live on this disk."
  type        = number
  default     = 100

  validation {
    condition     = var.boot_disk_size_gb >= 50 && var.boot_disk_size_gb <= 1024 && var.boot_disk_size_gb == floor(var.boot_disk_size_gb)
    error_message = "boot_disk_size_gb must be a whole number between 50 and 1024."
  }
}

variable "ssh_public_key_path" {
  description = "Local path to the SSH public key installed for the ubuntu VM account."
  type        = string
  default     = "~/.ssh/id_ed25519.pub"

  validation {
    condition     = length(trimspace(var.ssh_public_key_path)) > 0 && endswith(var.ssh_public_key_path, ".pub")
    error_message = "ssh_public_key_path must be non-empty and end in .pub."
  }
}

variable "allowed_ssh_cidr" {
  description = "Specific trusted IPv4 CIDR permitted to connect over SSH; unrestricted /0 ranges are rejected."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.allowed_ssh_cidr)) ? cidrnetmask(var.allowed_ssh_cidr) != "0.0.0.0" : false
    error_message = "allowed_ssh_cidr must be a valid specific IPv4 CIDR and must not be 0.0.0.0/0."
  }
}

variable "public_port" {
  description = "The single public application listener port: 443 for HTTPS or 8080 for an HTTP demo."
  type        = number
  default     = 443

  validation {
    condition     = var.public_port == 443 || var.public_port == 8080
    error_message = "public_port must be 443 (HTTPS) or 8080 (HTTP demo)."
  }
}

variable "ssh_via_tunnel_only" {
  description = "When true, omit the public TCP 22 firewall rule; SSH then requires a private management path."
  type        = bool
  default     = false
}

variable "app_via_tunnel_only" {
  description = "When true, omit public application ingress and bind Caddy to loopback for SSH forwarding."
  type        = bool
  default     = false
}

variable "app_repo_url" {
  description = "Public HTTPS GitHub URL without credentials; it is embedded in instance startup metadata."
  type        = string
  default     = "https://github.com/Klameta/Kibichi.git"

  validation {
    condition     = can(regex("^https://github\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\\.git)?$", var.app_repo_url))
    error_message = "app_repo_url must be a public GitHub HTTPS URL without embedded credentials or query strings."
  }
}

variable "app_repo_branch" {
  description = "Git branch to deploy from the application repository."
  type        = string
  default     = "github-from-claude"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9._/-]*$", var.app_repo_branch))
    error_message = "app_repo_branch must be a simple Git branch name without whitespace or shell metacharacters."
  }
}

variable "name_prefix" {
  description = "Prefix for Google Cloud resource names; use lowercase letters, digits, and hyphens."
  type        = string
  default     = "kibichi"

  validation {
    condition     = length(var.name_prefix) <= 20 && can(regex("^[a-z][a-z0-9]{2,19}(-[a-z0-9]+)*$", var.name_prefix))
    error_message = "name_prefix must start with a lowercase letter, contain at least three characters, and use only lowercase letters, digits, or non-trailing hyphens."
  }
}

variable "domain" {
  description = "Optional public DNS hostname. Empty derives an sslip.io hostname from the reserved public IP."
  type        = string
  default     = ""

  validation {
    condition     = var.domain == "" || (can(regex("^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.)+[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$", var.domain)) && !can(cidrhost("${var.domain}/32", 0)))
    error_message = "domain must be empty or a DNS hostname, not an IP address."
  }
}
