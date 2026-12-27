locals {
  e2e_target_routes = {
    for key, route in {
      "GET /e2e/target/{target_id}"    = { integration = "api", authorization_type = "NONE" }
      "PUT /e2e/target/{target_id}"    = local.tenant_route
      "DELETE /e2e/target/{target_id}" = local.tenant_route
    } : key => route if var.environment == "staging"
  }
}
