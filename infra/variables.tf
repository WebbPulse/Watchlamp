variable "aws_region" {
  description = "Primary AWS region for the stack. The confirmer Lambda and any CloudFront certificate land in us-east-1 through the use1 provider alias."
  type        = string
  default     = "us-west-2"
}

variable "environment" {
  description = "Deployment environment (production, staging)"
  type        = string
  default     = "production"

  validation {
    condition     = contains(["production", "staging"], var.environment)
    error_message = "environment must be 'production' or 'staging'"
  }
}

variable "aws_account_id" {
  description = "AWS account this workspace must deploy into: staging 774098480052, production 860922940110. The plan fails if the run role resolves to any other account."
  type        = string

  validation {
    condition     = contains(["774098480052", "860922940110"], var.aws_account_id)
    error_message = "aws_account_id must be a Watchlamp account: staging 774098480052 or production 860922940110."
  }

  validation {
    condition     = (var.environment == "production") == (var.aws_account_id == "860922940110")
    error_message = "environment and aws_account_id disagree: production deploys only into 860922940110 and staging only into 774098480052."
  }
}

variable "staging_profile" {
  description = "How much of the stack this environment provisions. 'none' switches the environment off."
  type        = string
  default     = "full"

  validation {
    condition     = contains(["none", "reduced", "full"], var.staging_profile)
    error_message = "staging_profile must be one of 'none', 'reduced', or 'full'."
  }

  validation {
    condition     = var.staging_profile != "none"
    error_message = "Refusing to plan: staging_profile is 'none', so this environment is switched off and no resources should be created in it. To stand this environment up, change staging_profile to 'reduced' or 'full' on the workspace in WebbPulse-Platform."
  }
}

variable "bootstrap_artifact_s3_key" {
  description = "Key of the zip, in this account's Lambda artifact bucket, that the API function is created from. It must already exist when the function is created; the module ignores it afterwards because the deploy workflow publishes the code. The deploy workflow seeds the bootstrap.zip key."
  type        = string
  default     = "lambda/watchlamp-api/bootstrap.zip"

  validation {
    condition     = can(regex("^lambda/watchlamp-api/[A-Za-z0-9._-]+\\.zip$", var.bootstrap_artifact_s3_key))
    error_message = "bootstrap_artifact_s3_key must be a zip under lambda/watchlamp-api/, the prefix the zip build uploads to."
  }
}

variable "domain_name" {
  description = "Registered apex domain. Production owns its hosted zone; staging will serve staging.<domain_name> from a delegated child zone."
  type        = string
  default     = "watchlamp.dev"
}

variable "parent_route53_zone_id" {
  description = "Hosted zone id of <domain_name> in the production account. Staging will write the NS delegation for staging.<domain_name> into it. Pushed to the staging workspace by WebbPulse-Platform (PLAT-294); unused until the delegation lands."
  type        = string
  default     = null
  nullable    = true
}

variable "identity_issuer" {
  description = "Issuer of the tenant access tokens the gateway verifies on every route marked require_identity_jwt, byte for byte the iss claim, https and without a trailing slash. API Gateway fetches <issuer>/.well-known/openid-configuration when it creates the JWT authorizer, so set this only once that issuer serves discovery. Null creates no authorizer: the marked routes then reach the app, whose claims dependency refuses every request with 401 because no authorizer verified a token."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.identity_issuer == null || can(regex("^https://[^/]+(/.*[^/])?$", var.identity_issuer))
    error_message = "identity_issuer must be an https URL without a trailing slash, or null."
  }
}
