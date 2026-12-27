locals {
  canary_metric_namespace = "Watchlamp/Checks"
  canary_metric_name      = "CanaryUp"
  canary_metric_dimensions = {
    Environment = var.environment
    Canary      = "api-health"
  }
}

resource "aws_cloudwatch_metric_alarm" "canary_not_running" {
  alarm_name        = "${local.prefix}-canary-not-running"
  alarm_description = "Watchlamp has not run a scheduled check in the last hour, so customers' monitors are probably not being checked either."

  namespace           = local.canary_metric_namespace
  metric_name         = local.canary_metric_name
  dimensions          = local.canary_metric_dimensions
  statistic           = "SampleCount"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"

  alarm_actions = [module.alarms.sns_topic_arn]
  ok_actions    = [module.alarms.sns_topic_arn]
}

resource "aws_cloudwatch_metric_alarm" "canary_not_up" {
  alarm_name        = "${local.prefix}-canary-not-up"
  alarm_description = "Watchlamp's own check of its API health page keeps failing, so either the API is down or checks are wrongly reporting sites as down."

  namespace           = local.canary_metric_namespace
  metric_name         = local.canary_metric_name
  dimensions          = local.canary_metric_dimensions
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = [module.alarms.sns_topic_arn]
  ok_actions    = [module.alarms.sns_topic_arn]
}
