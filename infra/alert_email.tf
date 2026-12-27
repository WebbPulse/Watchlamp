locals {
  alert_email_from = "alerts@${local.environment_domain}"

  alert_email_send_statement = {
    Sid    = "SendAlertEmail"
    Effect = "Allow"
    Action = ["ses:SendEmail"]
    Resource = concat(
      [module.alert_email.identity_arn, module.alert_email.configuration_set_arn],
      values(module.alert_email.verified_recipient_arns),
    )
  }
}

module "alert_email" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/ses-identity"
  version = "2.89.0"

  configuration_set_name = "${local.prefix}-alert-email"

  domain           = local.environment_domain
  mail_from_domain = "bounce.${local.environment_domain}"

  dkim_records_zone_id     = local.environment_zone_id
  create_dkim_records      = true
  create_mail_from_records = true
  dmarc_record             = "v=DMARC1; p=none;"

  verified_recipients = var.alert_email_verified_recipients
}

output "alert_email_from" {
  description = "Address alert and confirmation email is sent from"
  value       = local.alert_email_from
}

output "alert_email_configuration_set_name" {
  description = "SES configuration set alert and confirmation email is sent through"
  value       = module.alert_email.configuration_set_name
}
