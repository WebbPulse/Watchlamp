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

variable "domain_name" {
  description = "Registered apex domain. Production owns its hosted zone; staging serves staging.<domain_name> from a delegated child zone."
  type        = string
  default     = "watchlamp.dev"
}

variable "parent_route53_zone_id" {
  description = "Hosted zone id of <domain_name> in the production account. Staging writes the NS delegation for staging.<domain_name> into it. Pushed to the staging workspace by WebbPulse-Platform."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.environment != "staging" || var.parent_route53_zone_id != null
    error_message = "parent_route53_zone_id must be set on staging: staging.<domain_name> is delegated from the parent zone owned by the production workspace. WebbPulse-Platform pushes it to the workspace."
  }
}

variable "route53_write_role_arn" {
  description = "IAM role in the production account assumed to write the NS delegation for staging.<domain_name> into parent_route53_zone_id. Pushed to the staging workspace by WebbPulse-Platform; null configures no cross-account provider."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.environment != "staging" || var.route53_write_role_arn != null
    error_message = "route53_write_role_arn must be set on staging: the NS delegation for staging.<domain_name> is written into the parent zone through that role. WebbPulse-Platform pushes it to the workspace."
  }
}

variable "route53_read_role_arn" {
  description = "Read-only counterpart of route53_write_role_arn, assumed instead of it during plans on the WebbPulse control plane. Pushed by WebbPulse-Platform next to the writer; null when the writer is null."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.route53_write_role_arn == null || var.route53_read_role_arn != null
    error_message = "route53_read_role_arn must be set whenever route53_write_role_arn is: plans on the WebbPulse control plane assume the reader. WebbPulse-Platform pushes both to the workspace."
  }
}

variable "webbpulse_run_phase" {
  description = "Run phase the WebbPulse control plane exports as TF_VAR_webbpulse_run_phase: plan or apply. Plans assume route53_read_role_arn and applies route53_write_role_arn. Ephemeral so a saved plan never carries plan into its apply, and defaulted to apply so a run that never sets it keeps the writer."
  type        = string
  default     = "apply"
  ephemeral   = true

  validation {
    condition     = contains(["plan", "apply"], var.webbpulse_run_phase)
    error_message = "webbpulse_run_phase must be plan or apply."
  }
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

variable "staging_access_gate" {
  description = "Put the staging API behind the shared staging access gate, whose REQUEST authorizer admits only requests carrying the x-origin-verify value it keeps in SSM. WebbPulse-Platform sets this on staging workspaces only; production never receives it and every gate resource is skipped there."
  type        = bool
  default     = false
}

variable "staging_access_users" {
  description = "Email addresses allowed through the staging access gate; each becomes an invited Cognito user. WebbPulse-Platform sets this on staging workspaces only; production never receives it."
  type        = list(string)
  default     = []

  validation {
    condition     = !var.staging_access_gate || length(var.staging_access_users) > 0
    error_message = "staging_access_users must list at least one email when staging_access_gate is true. An empty list is a gate nobody can open."
  }
}

variable "alert_email_verified_recipients" {
  description = "Addresses verified as SES recipient identities, so an account still in the SES sandbox can send alert email to them. In the sandbox, sends to any other address fail. SES mails each one a verification link when it is added. Leave it empty in an account with SES production access."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for address in var.alert_email_verified_recipients : can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", address))])
    error_message = "Every alert_email_verified_recipients entry must be an email address."
  }
}
