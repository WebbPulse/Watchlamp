"""An email sink's recipient confirms through the link staging really mails it.

Staging alone receives mail, so the case skips everywhere else. As the first isolation test
account it creates an email sink addressed to a label of its own on the staging mailbox, and
deletes it afterwards. The recipient's confirmation record stays in that test org, because no
route deletes one.

Failures name statuses and counts only, never the message, the link or its token.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

import pytest
from pydantic import BaseModel
from webbpulse.e2e.identity import login

from e2e.inbound_mail import (
    CONFIRMATION_PATH,
    ConfirmationLinkError,
    MailNotReceivedError,
    confirmation_token,
    inbound_bucket,
    run_address,
    wait_for_message,
)
from e2e.isolation_tenants import (
    NOT_PROVISIONED_REASON,
    PREFIX_VARIABLE,
    TENANT_PARAMETERS,
    SsmReader,
    read_credential,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    import boto3
    from mypy_boto3_s3 import S3Client
    from webbpulse.e2e import E2EEnvironment
    from webbpulse.e2e.client import E2EClient

pytestmark = [pytest.mark.xdist_group("isolation")]

MAIL_ENVIRONMENT: Final = "staging"
"""The one stage that receives mail."""

SINKS_PATH: Final = "/v1/alert-sinks"
"""The alert sink collection."""


@dataclass(frozen=True)
class Inbox:
    """Where the stage stores the mail it receives.

    Attributes:
        s3: A boto3 S3 client, under the e2e role.
        bucket: The mail bucket.
    """

    s3: S3Client
    bucket: str


class RecipientState(BaseModel):
    """One recipient's confirmation state, as a sink read reports it.

    Attributes:
        address: The recipient.
        status: Its state.
        last_sent_at: When it was last mailed a link, if it was.
    """

    address: str
    status: str
    last_sent_at: str | None = None


class SavedSink(BaseModel):
    """The part of a saved email sink the case reads.

    Attributes:
        sink_id: The sink.
        recipient_status: Its recipients' states.
    """

    sink_id: str
    recipient_status: list[RecipientState]

    def only_recipient(self) -> RecipientState:
        """Return the sink's one recipient, failing the case when there is not exactly one.

        Returns:
            The recipient's state.
        """
        if len(self.recipient_status) != 1:
            pytest.fail(f"The sink reports {len(self.recipient_status)} recipients, expected 1")
        return self.recipient_status[0]


@pytest.fixture
def ssm_prefix(e2e_env: E2EEnvironment) -> str:
    """Return the test accounts' SSM path, or skip where no mail is received.

    Args:
        e2e_env: The run's environment.

    Returns:
        The path.
    """
    if e2e_env.environment != MAIL_ENVIRONMENT:
        pytest.skip(f"Only {MAIL_ENVIRONMENT} receives mail (infra/staging_inbound_mail.tf).")
    prefix = os.environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    if not prefix:
        pytest.skip(NOT_PROVISIONED_REASON)
    return prefix


@pytest.fixture
def inbox(ssm_prefix: str, boto3_session: boto3.session.Session) -> Inbox:
    """Locate the stage's stored mail.

    Args:
        ssm_prefix: The test accounts' SSM path, which carries the stage's resource prefix.
        boto3_session: The plugin's boto3 session, under the e2e role.

    Returns:
        The inbox.
    """
    account_id = boto3_session.client("sts").get_caller_identity()["Account"]
    return Inbox(s3=boto3_session.client("s3"), bucket=inbound_bucket(ssm_prefix, account_id))


@pytest.fixture
def tenant_client(ssm_prefix: str, anon: E2EClient, boto3_session: boto3.session.Session) -> E2EClient:
    """Sign the first isolation test account in with a client that may write.

    Args:
        ssm_prefix: The test accounts' SSM path.
        anon: The plugin's gated client with no identity.
        boto3_session: The plugin's boto3 session, under the e2e role.

    Returns:
        The account's client.
    """
    ssm: SsmReader = boto3_session.client("ssm")
    credential = read_credential(ssm, f"{ssm_prefix}/{TENANT_PARAMETERS[0]}")
    return login(anon, credential.email, credential.password.get_secret_value()).client


@pytest.fixture
def saved_sink(tenant_client: E2EClient, e2e_env: E2EEnvironment) -> Iterator[SavedSink]:
    """Save an email sink to an address of this run's own, and delete it afterwards.

    Args:
        tenant_client: The account's client.
        e2e_env: The run's environment.

    Yields:
        The sink as saved.
    """
    label = uuid.uuid4().hex
    domain = (urlsplit(e2e_env.api_base_url).hostname or "").removeprefix("api.")
    created = tenant_client.post(
        SINKS_PATH,
        json={
            "name": f"e2e email confirmation {label[:8]}",
            "type": "email",
            "enabled": True,
            "config": {"recipients": [run_address(domain, label)]},
        },
    )
    if created.status_code != HTTPStatus.CREATED:
        pytest.fail(f"POST {SINKS_PATH} answered {created.status_code}")
    sink_id = str(created.json()["sink_id"])
    try:
        yield SavedSink.model_validate(created.json())
    finally:
        deleted = tenant_client.delete(f"{SINKS_PATH}/{sink_id}")
        if deleted.status_code != HTTPStatus.NO_CONTENT:
            pytest.fail(f"DELETE of the case's sink answered {deleted.status_code}")


def test_a_recipient_confirms_through_the_emailed_link(
    saved_sink: SavedSink,
    tenant_client: E2EClient,
    anon: E2EClient,
    e2e_env: E2EEnvironment,
    inbox: Inbox,
) -> None:
    """A saved sink's recipient is mailed a link, and following it confirms them."""
    recipient = saved_sink.only_recipient()
    if recipient.status != "pending" or recipient.last_sent_at is None:
        pytest.fail(f"The new recipient is {recipient.status}, mailed: {recipient.last_sent_at is not None}")

    try:
        message = wait_for_message(inbox.s3, inbox.bucket, recipient.address)
        token = confirmation_token(message, e2e_env.api_base_url)
    except (MailNotReceivedError, ConfirmationLinkError) as error:
        pytest.fail(str(error), pytrace=False)

    confirmed = anon.post(CONFIRMATION_PATH, json={"token": token.get_secret_value()})
    if confirmed.status_code != HTTPStatus.OK:
        pytest.fail(f"POST {CONFIRMATION_PATH} answered {confirmed.status_code}", pytrace=False)

    read = tenant_client.get(f"{SINKS_PATH}/{saved_sink.sink_id}")
    if read.status_code != HTTPStatus.OK:
        pytest.fail(f"GET of the case's sink answered {read.status_code}")
    status = SavedSink.model_validate(read.json()).only_recipient().status
    if status != "confirmed":
        pytest.fail(f"The recipient is {status} after following the link")
