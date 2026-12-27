module "alarms" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/api-alarms"
  version = "2.89.0"

  name_prefix         = local.prefix
  notification_emails = ["tyler@webbpulse.com"]

  alarms = {
    api_5xx                  = false
    lambda_account_errors    = false
    lambda_account_throttles = false
  }
}
