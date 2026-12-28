"""The Lambda entrypoint serves every domain on one application."""

from __future__ import annotations

from app.lambda_api import API, build
from app.lazy_domains import DomainLoader


def test_entrypoint_builds_every_route() -> None:
    """The deployed build carries every domain's routes, alert sinks, status pages and identity included."""
    app = build()
    loader = app.state.domain_loader
    assert isinstance(loader, DomainLoader)
    loader.load_all()
    paths = set(app.openapi()["paths"])

    assert paths == {
        "/v1/monitors",
        "/v1/monitors/{monitor_id}",
        "/v1/monitors/{monitor_id}/results",
        "/v1/monitors/{monitor_id}/uptime",
        "/v1/incidents",
        "/v1/incidents/{incident_id}",
        "/v1/incidents/{incident_id}/updates",
        "/v1/maintenance",
        "/v1/maintenance/{maintenance_id}",
        "/v1/status-pages",
        "/v1/status-pages/{page_id}",
        "/v1/alert-sinks",
        "/v1/alert-sinks/{sink_id}",
        "/v1/alert-sinks/{sink_id}/recipients/resend",
        "/v1/alert-sinks/{sink_id}/test",
        "/v1/incidents/{incident_id}/deliveries",
        "/v1/email-confirmations",
        "/v1/email-unsubscribes",
        "/v1/email-unsubscribes/one-click",
        "/v1/integrations/linear/install",
        "/v1/integrations/linear/callback",
        "/v1/integrations/linear/complete",
        "/v1/integrations/linear/sinks/{sink_id}/teams",
        "/v1/org/invites",
        "/v1/org/invites/accept",
        "/v1/org/invites/{invite_id}",
        "/v1/org/invites/{invite_id}/resend",
        "/v1/org/members",
        "/v1/org/members/{user_id}",
        "/v1/org/memberships",
        "/v1/org/switch",
        "/v1/api-keys",
        "/v1/api-keys/{key_id}",
        "/v1/api-keys/{key_id}/rotate",
        "/api/auth/oauth/providers",
        "/api/auth/passkeys/availability",
        "/api/auth/register",
        "/api/auth/login",
        "/api/auth/password",
        "/api/auth/refresh",
        "/api/auth/logout",
        "/api/auth/logout-all",
        "/api/auth/sessions",
        "/api/auth/sessions/revoke-others",
        "/api/auth/sessions/{family_id}",
        "/api/auth/step-up",
    }


def test_entrypoint_service_name() -> None:
    """Logs and traces carry the service name Terraform sets."""
    assert API.service_name == "watchlamp-api"
