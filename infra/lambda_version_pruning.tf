locals {
  pruned_function_names = [
    local.check_worker_function_name,
    local.email_feedback_function_name,
    local.status_renderer_function_name,
  ]

  lambda_arn_prefix = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function"

  pruned_function_arns = [for name in local.pruned_function_names : "${local.lambda_arn_prefix}:${name}"]
}

resource "aws_iam_role_policy" "pruner_standalone_functions" {
  name = "prune-standalone-function-versions"
  role = module.api_lambda.pruner_function_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadAliasesAndVersions"
        Effect   = "Allow"
        Action   = ["lambda:ListAliases", "lambda:ListVersionsByFunction"]
        Resource = local.pruned_function_arns
      },
      {
        Sid      = "DeleteQualifiedVersionsOnly"
        Effect   = "Allow"
        Action   = ["lambda:DeleteFunction"]
        Resource = [for arn in local.pruned_function_arns : "${arn}:*"]
      },
    ]
  })
}

resource "aws_cloudwatch_event_target" "prune_standalone_functions" {
  rule      = module.api_lambda.pruner_function_name
  target_id = "prune-standalone-functions"
  arn       = "${local.lambda_arn_prefix}:${module.api_lambda.pruner_function_name}"
  input     = jsonencode({ function_names = local.pruned_function_names })

  depends_on = [
    aws_iam_role_policy.pruner_standalone_functions,
    aws_lambda_alias.check_worker,
    aws_lambda_alias.email_feedback,
    aws_lambda_alias.status_renderer,
  ]
}
