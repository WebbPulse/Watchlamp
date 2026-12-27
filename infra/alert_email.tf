locals {
  alert_email_from = "alerts@${local.environment_domain}"

  alert_email_configuration_set_name = "${local.prefix}-alert-email"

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

  configuration_set_name = local.alert_email_configuration_set_name

  domain           = local.environment_domain
  mail_from_domain = "bounce.${local.environment_domain}"

  dkim_records_zone_id     = local.environment_zone_id
  create_dkim_records      = true
  create_mail_from_records = true
  dmarc_record             = "v=DMARC1; p=none;"

  notification_topic_arn   = "${local.email_feedback_topic_arn_prefix}:${aws_sns_topic.email_feedback.name}"
  notification_event_types = ["BOUNCE", "COMPLAINT"]

  verified_recipients = var.alert_email_verified_recipients
}

output "alert_email_from" {
  description = "Address alert and confirmation email is sent from, `alerts@` the environment domain, passed to the API and alert worker as `ALERT_EMAIL_FROM`"
  value       = local.alert_email_from
}

output "alert_email_configuration_set_name" {
  description = "SES configuration set alert and confirmation email is sent through, passed to the API and alert worker as `ALERT_EMAIL_CONFIGURATION_SET`"
  value       = module.alert_email.configuration_set_name
}
