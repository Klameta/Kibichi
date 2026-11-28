plugin "terraform" {
  enabled = true
  version = "0.17.0"
  source  = "github.com/terraform-linters/tflint-ruleset-terraform"
}

# OCI resources are grouped in focused files rather than a single main.tf.
rule "terraform_standard_module_structure" {
  enabled = false
}
