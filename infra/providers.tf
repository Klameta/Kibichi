provider "oci" {
  # The OCI provider reads ~/.oci/config by default; credentials stay outside the repository.
  config_file_profile = var.oci_profile
  region              = var.region
}
