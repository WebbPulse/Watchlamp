module "secrets" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/app-secrets"
  version = "2.70.0"

  name_prefix = "${local.project}/${var.environment}"

  secrets = {
    envelope-master = {
      description             = "Master key for Watchlamp's PurposeEnvelope, sealing monitor header values and alert sink tokens. Populated out of band from 1Password; Terraform never holds the value."
      recovery_window_in_days = 30
    }
  }

  policy_actions = ["secretsmanager:GetSecretValue"]
}
