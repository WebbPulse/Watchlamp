locals {
  email_feedback_topic_name = "${local.prefix}-email-feedback"

  email_feedback_topic_arn_prefix = "arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}"

  email_feedback_function_name = "${local.prefix}-email-feedback"

  email_feedback_function_arn = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.email_feedback_function_name}"

  email_feedback_timeout_seconds = 30

  email_feedback_queue_visibility_seconds = 6 * local.email_feedback_timeout_seconds
}

resource "aws_sns_topic" "email_feedback" {
  name = local.email_feedback_topic_name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowSesPublish"
        Effect    = "Allow"
        Principal = { Service = "ses.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = "${local.email_feedback_topic_arn_prefix}:${local.email_feedback_topic_name}"
        Condition = {
          StringEquals = {
            "aws:SourceAccount" = data.aws_caller_identity.current.account_id
            "aws:SourceArn"     = "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:configuration-set/${local.alert_email_configuration_set_name}"
          }
        }
      },
    ]
  })
}

module "email_feedback_queue" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-email-feedback"

  visibility_timeout_seconds = local.email_feedback_queue_visibility_seconds
  consumer_timeout_seconds   = local.email_feedback_timeout_seconds
  max_receive_count          = 8
}

resource "aws_sqs_queue_policy" "email_feedback" {
  queue_url = module.email_feedback_queue.queue_url

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowFeedbackTopic"
        Effect    = "Allow"
        Principal = { Service = "sns.amazonaws.com" }
        Action    = "sqs:SendMessage"
        Resource  = module.email_feedback_queue.queue_arn
        Condition = {
          ArnEquals = { "aws:SourceArn" = aws_sns_topic.email_feedback.arn }
        }
      },
    ]
  })
}

resource "aws_sns_topic_subscription" "email_feedback" {
  topic_arn            = aws_sns_topic.email_feedback.arn
  protocol             = "sqs"
  endpoint             = module.email_feedback_queue.queue_arn
  raw_message_delivery = true

  depends_on = [aws_sqs_queue_policy.email_feedback]
}

resource "aws_cloudwatch_metric_alarm" "email_feedback_dead_letters" {
  alarm_name        = "${local.prefix}-email-feedback-dead-letters"
  alarm_description = "Watchlamp could not process an SES bounce or complaint, waiting in ${module.email_feedback_queue.dead_letter_queue_name}, so its address may still be mailed."

  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = module.email_feedback_queue.dead_letter_queue_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

module "email_feedback" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-function"
  version = "2.89.0"

  function_name = local.email_feedback_function_name
  description   = "Unconfirms email recipients that hard bounce or complain"
  runtime       = "python3.13"
  handler       = "app.email_feedback_worker.handler"
  architectures = ["arm64"]
  memory_size   = 512
  timeout       = local.email_feedback_timeout_seconds

  bootstrap_package = "placeholder"

  environment_variables = {
    ENVIRONMENT           = var.environment
    SERVICE_NAME          = "watchlamp-email-feedback"
    DYNAMODB_TABLE_PREFIX = local.prefix
  }

  log_retention_days    = 7
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"
  enable_log_write      = true
  tracing_mode          = "Active"
}

resource "aws_lambda_alias" "email_feedback" {
  name             = "live"
  function_name    = module.email_feedback.function_name
  function_version = module.email_feedback.version

  lifecycle {
    ignore_changes = [function_version]
  }
}

resource "aws_iam_role_policy" "email_feedback" {
  name = "email-feedback"
  role = module.email_feedback.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "UnconfirmRecipients"
        Effect   = "Allow"
        Action   = ["dynamodb:UpdateItem"]
        Resource = module.dynamodb.table_arns_list
      },
    ]
  })
}

module "email_feedback_events" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-event-source"
  version = "2.89.0"

  function_name            = aws_lambda_alias.email_feedback.arn
  function_timeout_seconds = local.email_feedback_timeout_seconds
  role_name                = module.email_feedback.role_name
  policy_name_prefix       = "email-feedback-queue"

  event_sources = {
    feedback = {
      source_arn                       = module.email_feedback_queue.queue_arn
      batch_size                       = 10
      maximum_concurrency              = 2
      queue_visibility_timeout_seconds = local.email_feedback_queue_visibility_seconds
    }
  }
}

resource "aws_iam_role_policy" "github_actions_email_feedback_deploy" {
  name = "email-feedback-deploy"
  role = module.github_actions_role.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "PublishCode"
        Effect = "Allow"
        Action = [
          "lambda:UpdateFunctionCode",
          "lambda:PublishVersion",
          "lambda:GetFunction",
          "lambda:GetFunctionConfiguration",
          "lambda:GetAlias",
          "lambda:UpdateAlias",
        ]
        Resource = [local.email_feedback_function_arn, "${local.email_feedback_function_arn}:*"]
      },
    ]
  })
}

resource "aws_iam_role_policy" "pruner_email_feedback" {
  name = "prune-email-feedback-versions"
  role = module.api_lambda.pruner_function_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadAliasesAndVersions"
        Effect   = "Allow"
        Action   = ["lambda:ListAliases", "lambda:ListVersionsByFunction"]
        Resource = [local.email_feedback_function_arn]
      },
      {
        Sid      = "DeleteQualifiedVersionsOnly"
        Effect   = "Allow"
        Action   = ["lambda:DeleteFunction"]
        Resource = ["${local.email_feedback_function_arn}:*"]
      },
    ]
  })
}

resource "aws_cloudwatch_event_target" "prune_email_feedback" {
  rule      = module.api_lambda.pruner_function_name
  target_id = "prune-email-feedback"
  arn       = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${module.api_lambda.pruner_function_name}"
  input     = jsonencode({ function_names = [module.email_feedback.function_name] })

  depends_on = [aws_iam_role_policy.pruner_email_feedback]
}

output "email_feedback_function_name" {
  description = "Name of the Lambda function that unconfirms recipients SES reports as bounced or complaining"
  value       = module.email_feedback.function_name
}
