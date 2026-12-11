module "dynamodb" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/dynamodb-tables"
  version = "2.65.0"

  name_prefix = local.prefix

  tables = {
    main = {
      attributes = [
        { name = "PK", type = "S" },
        { name = "SK", type = "S" },
      ]
      hash_key      = "PK"
      range_key     = "SK"
      ttl_attribute = "expires_at"
    }
    users = {
      attributes = [
        { name = "id", type = "S" },
        { name = "email_lower", type = "S" },
      ]
      hash_key               = "id"
      point_in_time_recovery = true
      global_secondary_indexes = [
        { name = "email_lower-index", hash_key = "email_lower" },
      ]
    }
  }

  point_in_time_recovery = var.environment == "production"
  deletion_protection    = var.environment == "production"
}
