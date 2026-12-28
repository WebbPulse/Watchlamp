"""Watchlamp's settings, on top of the shared package's base.

Constructing the settings reads no AWS: the envelope master key is named here by its
secret and read from Secrets Manager only when a value is first sealed or opened.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, ClassVar, Final

from pydantic import Field, SecretStr
from webbpulse.config import BaseServiceSettings

if TYPE_CHECKING:
    from collections.abc import Sequence

LOCAL_DEV_ORIGINS: Final[tuple[str, ...]] = (
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
    "http://localhost:5173",
    "http://localhost:5174",
)
"""The dashboard and status page dev and preview origins, allowed by CORS only when local.

Deployed stacks leave CORS to API Gateway, but a local stack has no gateway in front of it,
so the app answers the browser's preflight itself.
"""


class Settings(BaseServiceSettings):
    """Watchlamp's settings, read from the environment case-insensitively.

    Attributes:
        localhost_origins: The origins CORS also allows when the environment is local.
        dynamodb_table_prefix: The prefix every physical table name starts with.
        dynamodb_endpoint_url: A DynamoDB Local endpoint, or None to reach AWS.
        event_bus_name: The product's EventBridge bus, empty where none exists.
        envelope_master_secret_id: The Secrets Manager secret holding the envelope master
            key, `watchlamp/<env>/envelope-master`, empty where none is deployed.
        envelope_master_key: A master key for local runs and tests only, used when no
            secret is named.
        alert_queue_urls: The SQS queue each alert sink type is delivered through, by sink
            type, read from `ALERT_QUEUE_URLS` as JSON. A type with no queue is not dispatched.
        alert_email_from: The verified SES address alert email is sent from, empty until one
            is set up.
        alert_email_configuration_set: The SES configuration set every email is sent through,
            which publishes its bounces and complaints, empty to name none.
        alert_email_daily_cap: The most recipients an org's alert and confirmation email
            may reach in one UTC day.
        api_url: The public API origin, which email confirmation links point at, empty
            where none is configured.
        standupless_alerts_url: The Standupless alert intake (`POST /v1/alerts`) the
            Standupless sink pages through, empty where none is configured.
        status_domain: The shared status domain each page is served under as
            `<slug>.<status_domain>`, empty where none is served.
        status_hosts_kvs_arn: The CloudFront KeyValueStore the status host router reads,
            empty to keep host routes in memory.
        status_certificate_arn: The ACM certificate the status page distribution serves,
            empty where there is none.
        status_pending_certificate_arn: The ACM certificate of custom domains awaiting
            validation, empty where none is pending.
        status_page_bucket: The S3 bucket each page's rendered `status.json` is written to,
            empty to keep the documents in memory.
        check_schedule_group: The EventBridge Scheduler group every shard's schedule is
            created in, empty where shards are not scheduled.
        check_scheduler_role_arn: The role EventBridge Scheduler assumes to invoke the check
            worker, empty where shards are not scheduled.
        check_worker_arn: The check worker alias each shard's schedule invokes, empty where
            shards are not scheduled.
        check_second_pass_queue_url: The SQS queue a 30-second shard's second pass is delayed
            on, empty where none is deployed.
        check_confirmer_arn: The second-region confirmer alias a failing check is re-run on,
            empty to re-run it in process instead.
        dashboard_url: The Watchlamp dashboard origin: the Linear install returns the
            browser here, and Linear issues link back to incidents under it.
        linear_client_id: The Linear OAuth app's client id, empty where none is configured.
        linear_client_secret_id: The Secrets Manager secret holding the Linear OAuth app's
            client secret, `watchlamp/<env>/linear-client-secret`, empty where none is deployed.
        linear_client_secret: A Linear client secret for local runs and tests only, used when
            no secret is named.
        linear_redirect_uri: The OAuth callback URL registered on the Linear app, empty where
            none is configured.
    """

    localhost_origins: ClassVar[Sequence[str]] = LOCAL_DEV_ORIGINS

    dynamodb_table_prefix: str = "watchlamp-local"
    dynamodb_endpoint_url: str | None = None
    event_bus_name: str = ""
    envelope_master_secret_id: str = ""
    envelope_master_key: SecretStr | None = None
    alert_queue_urls: dict[str, str] = Field(default_factory=dict)
    alert_email_from: str = ""
    alert_email_configuration_set: str = ""
    alert_email_daily_cap: int = Field(default=500, ge=0)
    api_url: str = ""
    standupless_alerts_url: str = ""
    status_domain: str = ""
    status_hosts_kvs_arn: str = ""
    status_certificate_arn: str = ""
    status_pending_certificate_arn: str = ""
    status_page_bucket: str = ""
    check_schedule_group: str = ""
    check_scheduler_role_arn: str = ""
    check_worker_arn: str = ""
    check_second_pass_queue_url: str = ""
    check_confirmer_arn: str = ""
    dashboard_url: str = ""
    linear_client_id: str = ""
    linear_client_secret_id: str = ""
    linear_client_secret: SecretStr | None = None
    linear_redirect_uri: str = ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, built on first use rather than at import.

    Returns:
        The cached settings instance.
    """
    return Settings()


def reset_settings_cache() -> None:
    """Drop the cached settings, for tests that change the environment."""
    get_settings.cache_clear()
