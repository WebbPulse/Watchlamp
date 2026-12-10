variable "stripe_billing_enabled" {
  description = "Whether this environment manages Watchlamp's Stripe objects (products, prices, meters, the webhook endpoint and the portal configuration). Staging turns it on with a test-mode key. Production stays off until the Stripe account is activated (OWN-6) and a live-mode key is in the production workspace. Off creates nothing in Stripe and needs no key."
  type        = bool
  default     = false
}

variable "stripe_api_key" {
  description = "Restricted Stripe key Terraform writes Watchlamp's Stripe account with: rk_test_ on staging, rk_live_ on production. Scoped to write Products, Prices, Billing meters, Webhook endpoints, Customer portal and Tax rates only. Set as a sensitive workspace variable through the control plane's variable API from the Watchlamp 1Password vault; never committed to tfvars. Ephemeral, so it never lands in a plan or state. Null is allowed only while stripe_billing_enabled is false."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true
  ephemeral   = true

  validation {
    condition     = var.stripe_api_key == null || can(regex("^rk_(test|live)_[A-Za-z0-9]+$", var.stripe_api_key))
    error_message = "stripe_api_key must be a Stripe restricted key (rk_test_ or rk_live_), never a standard secret key."
  }

  validation {
    condition     = !var.stripe_billing_enabled || var.stripe_api_key != null
    error_message = "stripe_billing_enabled is true but stripe_api_key is not set. Put the Terraform restricted key in this workspace's sensitive stripe_api_key variable, or set stripe_billing_enabled to false."
  }

  validation {
    condition     = var.stripe_api_key == null || startswith(coalesce(var.stripe_api_key, "rk_test_"), var.environment == "production" ? "rk_live_" : "rk_test_")
    error_message = "stripe_api_key is in the wrong mode for this environment: staging takes an rk_test_ key and production an rk_live_ key."
  }
}
