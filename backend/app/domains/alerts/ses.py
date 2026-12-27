"""Sending alert email: the sender seam and its SES implementation.

SES answers a message it will never accept with a client error naming why, and anything
else it cannot do right now with a throttle or a server error. The first is permanent for
that message and the second is retried, so the sender sorts them before the sink sees them.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol, TypedDict

from botocore.exceptions import BotoCoreError, ClientError

from app.domains.alerts.registry import PermanentDeliveryError, TransientDeliveryError

if TYPE_CHECKING:
    from mypy_boto3_sesv2 import SESV2Client

REJECTED_ERROR_CODES: Final = frozenset(
    {"BadRequestException", "MailFromDomainNotVerifiedException", "MessageRejected", "NotFoundException"}
)
"""SES error codes that no retry of the same message will fix."""

ORG_TAG: Final = "org_id"
"""The SES message tag naming the org an email is sent for, which bounce and complaint events carry back."""


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """One email ready to send.

    Attributes:
        org_id: The org it is sent for.
        sender: The verified From address.
        recipients: The To addresses.
        subject: The subject, on one line.
        text: The plain-text body.
        html: The HTML body.
        headers: Extra headers, such as the incident's dedup key.
    """

    org_id: str
    sender: str
    recipients: tuple[str, ...]
    subject: str
    text: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)


class EmailSender(Protocol):
    """Sends one email."""

    def send(self, message: EmailMessage) -> str:
        """Send the message.

        Args:
            message: The message.

        Returns:
            The provider's message id.
        """
        ...


class _Configuration(TypedDict, total=False):
    """The configuration set argument of a send, absent when none is named."""

    ConfigurationSetName: str


class SesEmailSender:
    """Sends email through SES v2, creating its client on first use."""

    def __init__(self, client: SESV2Client | None = None, *, configuration_set: str = "") -> None:
        """Bind the sender to a client.

        Args:
            client: An SES v2 client, or None to create one on first send.
            configuration_set: The configuration set to send through, empty to name none.
        """
        self._client = client
        self._configuration_set = configuration_set
        self._lock = threading.Lock()

    def _ses(self) -> SESV2Client:
        """Return the injected client, or a default one created on first use.

        Returns:
            The client.
        """
        with self._lock:
            if self._client is None:
                import boto3  # noqa: PLC0415

                client: SESV2Client = boto3.client("sesv2")
                self._client = client
            return self._client

    def send(self, message: EmailMessage) -> str:
        """Send the message through SES, tagged with its org.

        Args:
            message: The message.

        Returns:
            The SES message id.

        Raises:
            PermanentDeliveryError: When SES rejects the message itself.
            TransientDeliveryError: When SES is throttling, failing or unreachable.
        """
        configuration: _Configuration = (
            {"ConfigurationSetName": self._configuration_set} if self._configuration_set else {}
        )
        try:
            response = self._ses().send_email(
                **configuration,
                EmailTags=[{"Name": ORG_TAG, "Value": message.org_id}],
                FromEmailAddress=message.sender,
                Destination={"ToAddresses": list(message.recipients)},
                Content={
                    "Simple": {
                        "Subject": {"Data": message.subject, "Charset": "UTF-8"},
                        "Body": {
                            "Text": {"Data": message.text, "Charset": "UTF-8"},
                            "Html": {"Data": message.html, "Charset": "UTF-8"},
                        },
                        "Headers": [{"Name": name, "Value": value} for name, value in message.headers.items()],
                    }
                },
            )
        except ClientError as error:
            code = str(error.response.get("Error", {}).get("Code", "Unknown"))
            if code in REJECTED_ERROR_CODES:
                msg = f"SES rejected the message: {code}"
                raise PermanentDeliveryError(msg, disable_sink=False) from error
            msg = f"SES failed: {code}"
            raise TransientDeliveryError(msg) from error
        except BotoCoreError as error:
            msg = f"SES unreachable: {type(error).__name__}"
            raise TransientDeliveryError(msg) from error
        return response.get("MessageId", "")
