locals {
  alert_email_from = "alerts@${local.environment_domain}"

  alert_email_configuration_set_name = "${local.prefix}-alert-email"

  alert_email_ses_arn_prefix = "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}"

  alert_email_configuration_set_arn = "${local.alert_email_ses_arn_prefix}:configuration-set/${local.alert_email_configuration_set_name}"

  alert_email_send_statement = {
    Sid    = "SendAlertEmail"
    Effect = "Allow"
    Action = ["ses:SendEmail"]
    Resource = concat(
      ["${local.alert_email_ses_arn_prefix}:identity/${local.environment_domain}", local.alert_email_configuration_set_arn],
      [for address in sort(distinct(var.alert_email_verified_recipients)) : "${local.alert_email_ses_arn_prefix}:identity/${address}"],
      local.inbound_mail_recipient_identity_arns,
    )
  }
}

module "alert_email" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/ses-identity"
  version = "2.106.0"

  configuration_set_name = "${local.prefix}-identity-default"

  domain           = local.environment_domain
  mail_from_domain = "bounce.${local.environment_domain}"

  dkim_records_zone_id     = local.environment_zone_id
  create_dkim_records      = true
  create_mail_from_records = true
  dmarc_record             = "v=DMARC1; p=none;"

  verified_recipients = var.alert_email_verified_recipients
}

resource "aws_sesv2_configuration_set" "alert_email" {
  configuration_set_name = local.alert_email_configuration_set_name

  reputation_options {
    reputation_metrics_enabled = true
  }

  sending_options {
    sending_enabled = true
  }

  suppression_options {
    suppressed_reasons = []
  }

  lifecycle {
    ignore_changes = [delivery_options]
  }

  depends_on = [module.alert_email]
}

resource "aws_sesv2_configuration_set_event_destination" "alert_email_feedback" {
  configuration_set_name = aws_sesv2_configuration_set.alert_email.configuration_set_name
  event_destination_name = "notifications"

  event_destination {
    enabled              = true
    matching_event_types = ["BOUNCE", "COMPLAINT"]

    sns_destination {
      topic_arn = aws_sns_topic.email_feedback.arn
    }
  }
}

output "alert_email_from" {
  description = "Address alert and confirmation email is sent from, `alerts@` the environment domain, passed to the API and alert worker as `ALERT_EMAIL_FROM`"
  value       = local.alert_email_from
}

output "alert_email_configuration_set_name" {
  description = "SES configuration set alert and confirmation email is sent through, passed to the API and alert worker as `ALERT_EMAIL_CONFIGURATION_SET`"
  value       = aws_sesv2_configuration_set.alert_email.configuration_set_name
}
