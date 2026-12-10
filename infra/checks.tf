locals {
  check_worker_function_name    = "${local.prefix}-check-worker"
  check_confirmer_function_name = "${local.prefix}-check-confirmer"

  check_worker_timeout_seconds    = 300
  check_confirmer_timeout_seconds = 45

  check_second_pass_visibility_seconds = 6 * local.check_worker_timeout_seconds

  check_worker_alias_arn = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.check_worker_function_name}:live"

  check_confirmer_artifact_bucket_name = "${local.prefix}-confirmer-${data.aws_caller_identity.current.account_id}-use1"

  check_scheduling_policy_statements = [
    {
      Sid      = "ShardSchedules"
      Effect   = "Allow"
      Action   = ["scheduler:CreateSchedule", "scheduler:GetSchedule", "scheduler:DeleteSchedule"]
      Resource = ["arn:aws:scheduler:${var.aws_region}:${data.aws_caller_identity.current.account_id}:schedule/${aws_scheduler_schedule_group.checks.name}/*"]
    },
    {
      Sid      = "PassSchedulerRole"
      Effect   = "Allow"
      Action   = ["iam:PassRole"]
      Resource = [aws_iam_role.check_scheduler.arn]
      Condition = {
        StringEquals = { "iam:PassedToService" = "scheduler.amazonaws.com" }
      }
    },
  ]

  check_worker_policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid    = "MainTable"
          Effect = "Allow"
          Action = [
            "dynamodb:BatchGetItem",
            "dynamodb:ConditionCheckItem",
            "dynamodb:DeleteItem",
            "dynamodb:GetItem",
            "dynamodb:PutItem",
            "dynamodb:Query",
            "dynamodb:UpdateItem",
          ]
          Resource = concat(
            module.dynamodb.table_arns_list,
            [for arn in module.dynamodb.table_arns_list : "${arn}/index/*"],
          )
        },
        {
          Sid      = "EventBus"
          Effect   = "Allow"
          Action   = ["events:PutEvents"]
          Resource = [aws_cloudwatch_event_bus.main.arn]
        },
        merge(module.secrets.read_policy_statement, { Sid = "EnvelopeMasterKey" }),
        {
          Sid      = "AlertQueues"
          Effect   = "Allow"
          Action   = ["sqs:SendMessage"]
          Resource = local.alert_queue_arns
        },
        {
          Sid      = "SecondPass"
          Effect   = "Allow"
          Action   = ["sqs:SendMessage"]
          Resource = [module.check_second_pass_queue.queue_arn]
        },
        {
          Sid      = "Confirm"
          Effect   = "Allow"
          Action   = ["lambda:InvokeFunction"]
          Resource = [aws_lambda_alias.check_confirmer.arn]
        },
      ],
      local.check_scheduling_policy_statements,
    )
  })

  check_deploy_function_arns = [
    "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.check_worker_function_name}",
    "arn:aws:lambda:us-east-1:${data.aws_caller_identity.current.account_id}:function:${local.check_confirmer_function_name}",
  ]
}

resource "aws_scheduler_schedule_group" "checks" {
  name = "${local.prefix}-checks"
}

data "aws_iam_policy_document" "check_scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "check_scheduler" {
  name               = "${local.prefix}-check-scheduler"
  description        = "Assumed by EventBridge Scheduler to invoke the check worker for each shard"
  assume_role_policy = data.aws_iam_policy_document.check_scheduler_assume.json
}

resource "aws_iam_role_policy" "check_scheduler_invoke" {
  name = "invoke-check-worker"
  role = aws_iam_role.check_scheduler.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "InvokeCheckWorker"
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = [aws_lambda_alias.check_worker.arn]
      },
    ]
  })
}

module "check_second_pass_queue" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.52.0"

  name = "${local.prefix}-check-second-pass"

  visibility_timeout_seconds = local.check_second_pass_visibility_seconds
  consumer_timeout_seconds   = local.check_worker_timeout_seconds
  message_retention_seconds  = 300
  max_receive_count          = 1
}

module "check_worker" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-function"
  version = "2.52.0"

  function_name = local.check_worker_function_name
  description   = "Runs one shard of monitor checks on its schedule and feeds the results to the incident engine"
  runtime       = "python3.13"
  handler       = "app.check_worker.handler"
  architectures = ["arm64"]
  memory_size   = 1024
  timeout       = local.check_worker_timeout_seconds

  code = {
    s3_bucket = local.lambda_artifact_bucket_name
    s3_key    = var.bootstrap_artifact_s3_key
  }

  environment_variables = {
    ENVIRONMENT           = var.environment
    SERVICE_NAME          = "watchlamp-check-worker"
    DYNAMODB_TABLE_PREFIX = local.prefix
    EVENT_BUS_NAME        = aws_cloudwatch_event_bus.main.name

    ENVELOPE_MASTER_SECRET_ID = module.secrets.arns["envelope-master"]
    ALERT_QUEUE_URLS          = jsonencode(local.alert_queue_urls)

    CHECK_SCHEDULE_GROUP        = aws_scheduler_schedule_group.checks.name
    CHECK_SCHEDULER_ROLE_ARN    = aws_iam_role.check_scheduler.arn
    CHECK_WORKER_ARN            = local.check_worker_alias_arn
    CHECK_SECOND_PASS_QUEUE_URL = module.check_second_pass_queue.queue_url
    CHECK_CONFIRMER_ARN         = aws_lambda_alias.check_confirmer.arn
  }

  log_retention_days    = 7
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"
  tracing_mode          = "Active"
}

resource "aws_lambda_alias" "check_worker" {
  name             = "live"
  function_name    = module.check_worker.function_name
  function_version = module.check_worker.version

  lifecycle {
    ignore_changes = [function_version]
  }
}

resource "aws_iam_role_policy" "check_worker" {
  name   = "check-worker"
  role   = module.check_worker.role_name
  policy = local.check_worker_policy
}

resource "aws_lambda_function_event_invoke_config" "check_worker" {
  function_name                = module.check_worker.function_name
  qualifier                    = aws_lambda_alias.check_worker.name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

module "check_second_pass_events" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-event-source"
  version = "2.52.0"

  function_name            = aws_lambda_alias.check_worker.arn
  function_timeout_seconds = local.check_worker_timeout_seconds
  role_name                = module.check_worker.role_name
  policy_name_prefix       = "check-second-pass"

  event_sources = {
    second-pass = {
      source_arn                       = module.check_second_pass_queue.queue_arn
      batch_size                       = 1
      maximum_concurrency              = 10
      queue_visibility_timeout_seconds = local.check_second_pass_visibility_seconds
    }
  }
}

module "check_confirmer_artifacts" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-artifacts-bucket"
  version = "2.52.0"

  providers = {
    aws = aws.use1
  }

  bucket = local.check_confirmer_artifact_bucket_name
}

resource "aws_s3_object_copy" "check_confirmer_bootstrap" {
  provider = aws.use1

  bucket = module.check_confirmer_artifacts.bucket
  key    = var.bootstrap_artifact_s3_key
  source = "${local.lambda_artifact_bucket_name}/${var.bootstrap_artifact_s3_key}"
}

module "check_confirmer" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-function"
  version = "2.52.0"

  providers = {
    aws = aws.use1
  }

  function_name = local.check_confirmer_function_name
  description   = "Re-runs a failing check from the second region so one region's network trouble opens no incident"
  runtime       = "python3.13"
  handler       = "app.check_worker.confirm_handler"
  architectures = ["arm64"]
  memory_size   = 512
  timeout       = local.check_confirmer_timeout_seconds

  code = {
    s3_bucket = module.check_confirmer_artifacts.bucket
    s3_key    = aws_s3_object_copy.check_confirmer_bootstrap.key
  }

  environment_variables = {
    ENVIRONMENT  = var.environment
    SERVICE_NAME = "watchlamp-check-confirmer"
  }

  log_retention_days    = 7
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"
  tracing_mode          = "Active"
}

resource "aws_lambda_alias" "check_confirmer" {
  provider = aws.use1

  name             = "live"
  function_name    = module.check_confirmer.function_name
  function_version = module.check_confirmer.version

  lifecycle {
    ignore_changes = [function_version]
  }
}

resource "aws_iam_role_policy" "api_check_scheduling" {
  name = "check-scheduling"
  role = module.api_lambda.role_name
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.check_scheduling_policy_statements
  })
}

resource "aws_iam_role_policy" "github_actions_check_deploy" {
  name = "check-functions-deploy"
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
        Resource = flatten([for arn in local.check_deploy_function_arns : [arn, "${arn}:*"]])
      },
      {
        Sid      = "SmokeInvoke"
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = [aws_lambda_alias.check_worker.arn, aws_lambda_alias.check_confirmer.arn]
      },
      {
        Sid      = "StageConfirmerArtifact"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject", "s3:GetObjectVersion"]
        Resource = ["${module.check_confirmer_artifacts.bucket_arn}/*"]
      },
    ]
  })
}

output "check_worker_function_name" {
  description = "Name of the Lambda function that runs each shard of monitor checks"
  value       = module.check_worker.function_name
}

output "check_confirmer_function_name" {
  description = "Name of the us-east-1 Lambda function that confirms a failing check from the second region"
  value       = module.check_confirmer.function_name
}

output "check_confirmer_artifact_bucket" {
  description = "us-east-1 bucket the deploy pipeline stages the confirmer's code in"
  value       = module.check_confirmer_artifacts.bucket
}

output "check_schedule_group_name" {
  description = "EventBridge Scheduler group holding one schedule per non-empty check shard"
  value       = aws_scheduler_schedule_group.checks.name
}

output "check_scheduler_role_arn" {
  description = "Role EventBridge Scheduler assumes to invoke the check worker"
  value       = aws_iam_role.check_scheduler.arn
}
