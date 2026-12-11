locals {
  stripe_account_id = "acct_1UkxnTRQtet8P5Wf"

  stripe_paid_tiers = {
    starter  = { name = "Starter", monthly_cents = 1200, included_synthetic_runs = 25000 }
    team     = { name = "Team", monthly_cents = 3900, included_synthetic_runs = 100000 }
    business = { name = "Business", monthly_cents = 12900, included_synthetic_runs = 500000 }
  }

  stripe_products = merge(
    {
      free = {
        name        = "Watchlamp Free"
        description = "10 monitors at a 3 minute interval, 1,000 synthetic runs, one status page and 7 days of history."
        tax_code    = "txcd_10103001"
      }
      monitor_overage = {
        name        = "Watchlamp extra monitors"
        description = "Monitors beyond the plan's included count, billed per block of 25."
        tax_code    = "txcd_10103001"
        unit_label  = "monitor"
      }
      synthetic_runs = {
        name        = "Watchlamp synthetic runs"
        description = "Synthetic check runs beyond the plan's included runs."
        tax_code    = "txcd_10103001"
        unit_label  = "run"
      }
    },
    {
      for key, tier in local.stripe_paid_tiers : key => {
        name     = "Watchlamp ${tier.name}"
        tax_code = "txcd_10103001"
      }
    },
  )

  stripe_prices = merge(
    {
      free_monthly = {
        product     = "free"
        nickname    = "Free monthly"
        lookup_key  = "watchlamp_free_monthly"
        unit_amount = 0
        recurring   = { interval = "month" }
      }
      monitor_overage = {
        product            = "monitor_overage"
        nickname           = "$10 per 25 extra monitors"
        lookup_key         = "watchlamp_monitor_overage"
        unit_amount        = 1000
        transform_quantity = { divide_by = 25, round = "up" }
        recurring          = { interval = "month", meter = "monitor_overage" }
      }
    },
    {
      for key, tier in local.stripe_paid_tiers : "${key}_monthly" => {
        product     = key
        nickname    = "${tier.name} monthly"
        lookup_key  = "watchlamp_${key}_monthly"
        unit_amount = tier.monthly_cents
        recurring   = { interval = "month" }
      }
    },
    {
      for key, tier in local.stripe_paid_tiers : "synthetic_runs_${key}" => {
        product    = "synthetic_runs"
        nickname   = "${tier.name}: ${tier.included_synthetic_runs} included, then $2 per 10k"
        lookup_key = "watchlamp_synthetic_runs_${key}"
        tiers_mode = "graduated"
        tiers = [
          { up_to = tostring(tier.included_synthetic_runs), unit_amount = 0 },
          { up_to = "inf", unit_amount_decimal = "0.02" },
        ]
        recurring = { interval = "month", meter = "synthetic_runs" }
      }
    },
  )
}

provider "stripe" {
  api_key = var.stripe_api_key
}

module "stripe_billing" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/stripe-billing"
  version = "2.70.0"
  count   = var.stripe_billing_enabled ? 1 : 0

  product           = local.project
  environment       = var.environment
  stripe_account_id = local.stripe_account_id
  live_mode         = var.environment == "production"

  stripe_webhook_url                   = "${module.api.api_url}/billing/stripe/webhook"
  stripe_webhook_secret_parameter_name = "/${local.project}/${var.environment}/stripe/webhook-signing-secret"

  products = local.stripe_products

  meters = {
    monitor_overage = {
      display_name = "Extra monitors"
      event_name   = "watchlamp_monitor_overage"
      aggregation  = "last"
    }
    synthetic_runs = {
      display_name = "Synthetic runs"
      event_name   = "watchlamp_synthetic_runs"
      aggregation  = "sum"
    }
  }

  prices = local.stripe_prices

  portal = {
    headline           = "Manage your Watchlamp subscription"
    default_return_url = module.dashboard.frontend_url
    cancel = {
      mode                 = "at_period_end"
      cancellation_reasons = ["too_expensive", "missing_features", "switched_service", "unused", "other"]
    }
  }
}
