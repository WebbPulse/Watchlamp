resource "aws_cloudwatch_metric_alarm" "ses_bounce_rate" {
  alarm_name        = "${local.prefix}-ses-bounce-rate"
  alarm_description = "Watchlamp's SES bounce rate has reached 2%, which risks AWS pausing our alert email."

  namespace           = "AWS/SES"
  metric_name         = "Reputation.BounceRate"
  statistic           = "Maximum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0.02
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = [module.alarms.sns_topic_arn]
  ok_actions    = [module.alarms.sns_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "ses_complaint_rate" {
  alarm_name        = "${local.prefix}-ses-complaint-rate"
  alarm_description = "Watchlamp's SES complaint rate has reached 0.05%, which risks AWS pausing our alert email."

  namespace           = "AWS/SES"
  metric_name         = "Reputation.ComplaintRate"
  statistic           = "Maximum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0.0005
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = [module.alarms.sns_topic_arn]
  ok_actions    = [module.alarms.sns_topic_arn]
}
