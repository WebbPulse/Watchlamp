module "secrets" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/app-secrets"
  version = "2.106.0"

  name_prefix = "${local.project}/${var.environment}"

  secrets = {
    envelope-master = {
      description             = "Master key for Watchlamp's PurposeEnvelope, sealing monitor header values and alert sink tokens. Generated once by Terraform through a write-only argument; the value never enters state, plan output or logs. Bumping version rotates it and makes every sealed value unreadable."
      recovery_window_in_days = 30
      generate                = true
      generate_length         = 64
      generate_special        = false
      version                 = 1
    }
  }

  policy_actions = ["secretsmanager:GetSecretValue"]
}
