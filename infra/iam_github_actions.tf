locals {
  github_actions_e2e_statements = concat(module.api.e2e_reader_policy_statements, local.e2e_isolation_statements)
}

module "github_actions_role" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/github-actions-role"
  version = "2.89.0"

  role_name = "${local.prefix}-github-actions-deploy"

  subjects = [
    "${local.github_repository_subject}:environment:${var.environment}",
  ]

  policy_statements = concat([
    {
      sid       = "SmokeInvokeApi"
      actions   = ["lambda:InvokeFunction"]
      resources = ["${module.api_lambda.function_arn}:*"]
    },
  ], local.github_actions_e2e_statements, flatten(module.staging_access_gate[*].ci_reader_policy_statements))

  codeartifact_read = {}

  lambda_artifact_upload = {}

  spa_deploy = {
    bucket_arns       = [module.dashboard.bucket_arn, module.status_page.bucket_arn]
    distribution_arns = [module.dashboard.distribution_arn, module.status_page.distribution_arn]
  }
}

module "github_actions_ci_role" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/github-actions-role"
  version = "2.89.0"

  role_name        = "${local.prefix}-github-actions-ci"
  role_description = "Read-only CodeArtifact access for pull request CI in WebbPulse/Watchlamp. Deploy permissions live on the separate github-actions-deploy role."

  create_oidc_provider = false
  oidc_provider_arn    = module.github_actions_role.oidc_provider_arn

  subjects = [
    "${local.github_repository_subject}:pull_request",
    "${local.github_repository_subject}:ref:refs/heads/staging",
    "${local.github_repository_subject}:ref:refs/heads/main",
  ]

  codeartifact_read = {}
}
