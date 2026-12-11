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

# tflint-ignore: terraform_unused_declarations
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
  description = "Key of the placeholder zip Terraform uploads to this account's Lambda artifact bucket and to the confirmer's us-east-1 bucket, which the lambda-function based functions (check-worker, status-renderer, check-confirmer) are created from. The lambda-api functions start from the module's own placeholder package and only use this key's directory as the deploy prefix. The functions ignore it once they exist, because the deploy workflow publishes the code. It must differ from the key the deploy workflow seeds, so Terraform never writes over a key CI owns."
  type        = string
  default     = "lambda/watchlamp-api/terraform-seed.zip"

  validation {
    condition     = can(regex("^lambda/watchlamp-api/[A-Za-z0-9._-]+\\.zip$", var.bootstrap_artifact_s3_key))
    error_message = "bootstrap_artifact_s3_key must be a zip under lambda/watchlamp-api/, the prefix the zip build uploads to."
  }

  validation {
    condition     = var.bootstrap_artifact_s3_key != "lambda/watchlamp-api/bootstrap.zip"
    error_message = "bootstrap_artifact_s3_key must not be lambda/watchlamp-api/bootstrap.zip: deploy-backend.yml seeds that key, and Terraform must not write over it."
  }
}

variable "domain_name" {
  description = "Registered apex domain. Production owns its hosted zone; staging will serve staging.<domain_name> from a delegated child zone."
  type        = string
  default     = "watchlamp.dev"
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

variable "status_page_domain" {
  description = "Shared status domain: each page is served at <slug>.<status_page_domain> through a wildcard certificate and record in this environment's hosted zone. Null serves status pages only from the CloudFront default hostname, which is the case until the environment holds a zone."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.status_page_domain == null || can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", var.status_page_domain))
    error_message = "status_page_domain must be a lowercase hostname without a wildcard or trailing dot."
  }

  validation {
    condition     = var.status_page_domain == null || endswith(coalesce(var.status_page_domain, "-"), ".${var.domain_name}")
    error_message = "status_page_domain must sit under domain_name, the zone its certificate validates and its wildcard record lives in."
  }
}

variable "status_page_custom_domains" {
  description = "Tenant custom domains the status page distribution serves, each an alternate domain name and a name on its certificate. Add a domain here only once the tenant has published the ACM validation CNAME that status_page_pending_certificate_validation lists for it, or the certificate cannot issue."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for host in var.status_page_custom_domains : can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", host))])
    error_message = "Every status page custom domain must be a lowercase hostname without a wildcard or trailing dot."
  }

  validation {
    condition     = length(distinct(var.status_page_custom_domains)) == length(var.status_page_custom_domains)
    error_message = "status_page_custom_domains contains a duplicate hostname."
  }

  validation {
    condition     = length(var.status_page_custom_domains) <= 99
    error_message = "A CloudFront distribution takes 100 alternate domain names by default, one of them the status domain wildcard."
  }

  validation {
    condition     = var.status_page_domain == null ? length(var.status_page_custom_domains) == 0 : alltrue([for host in var.status_page_custom_domains : !endswith(host, ".${coalesce(var.status_page_domain, "-")}")])
    error_message = "Custom domains need status_page_domain set, and none may sit under the status domain, which the wildcard already serves."
  }
}

variable "status_page_pending_custom_domains" {
  description = "Tenant custom domains awaiting DNS validation. They get a certificate of their own that is never attached, so ACM issues the validation CNAMEs the tenant must publish; once a domain validates, move it to status_page_custom_domains. ACM reuses the same CNAME for a domain across certificates in one account."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for host in var.status_page_pending_custom_domains : can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", host))])
    error_message = "Every pending custom domain must be a lowercase hostname without a wildcard or trailing dot."
  }

  validation {
    condition     = length(distinct(var.status_page_pending_custom_domains)) == length(var.status_page_pending_custom_domains)
    error_message = "status_page_pending_custom_domains contains a duplicate hostname."
  }

  validation {
    condition     = length(setintersection(var.status_page_pending_custom_domains, var.status_page_custom_domains)) == 0
    error_message = "A custom domain is either pending or served, not both."
  }
}
