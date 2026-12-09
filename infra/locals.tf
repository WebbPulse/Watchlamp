locals {
  project = "watchlamp"

  prefix = "${local.project}-${var.environment}"

  common_tags = {
    Project     = local.project
    Environment = var.environment
    ManagedBy   = "terraform"
  }

  github_repository_subject = "repo:WebbPulse@185014056/Watchlamp@1489550415"

  api_connect_src = "https://*.execute-api.${var.aws_region}.amazonaws.com"

  frontend_urls = [module.dashboard.frontend_url, module.status_page.frontend_url]
}
