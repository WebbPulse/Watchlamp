"""Reads the mail staging stores for the e2e mailbox, so a case can follow a confirmation link.

`infra/staging_inbound_mail.tf` accepts one mailbox, `e2e-mail@` the staging domain, and SES
stores what it receives in S3 for a day. SES also accepts any `+label` on that mailbox, so each
run addresses a label of its own and finds its message by the `To` header.

Anyone can mail the mailbox, so a message is trusted only as far as its label and a link to the
API under test. Message bodies and the token in a link are secrets here: errors carry counts
alone, and the token is held as a `SecretStr`.
"""

from __future__ import annotations

import re
import time
from email import message_from_bytes, policy
from email.utils import getaddresses
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from pydantic import SecretStr

if TYPE_CHECKING:
    from collections.abc import Callable
    from email.message import EmailMessage

    from mypy_boto3_s3 import S3Client

MAILBOX: Final = "e2e-mail"
"""The local part SES accepts mail for, before the `+label`."""

OBJECT_PREFIX: Final = "inbound/"
"""The key prefix the receipt rule stores messages under."""

CONFIRMATION_PATH: Final = "/v1/email-confirmations"
"""The path every confirmation link opens."""

MAX_MESSAGE_BYTES: Final = 256 * 1024
"""The largest message read, far above a confirmation email."""

DEFAULT_TIMEOUT: Final = 240.0
"""Seconds to wait for a message before giving up."""

DEFAULT_INTERVAL: Final = 5.0
"""Seconds between listings."""

_LINK: Final = re.compile(r"https?://[^\s<>\"]+")


class MailNotReceivedError(Exception):
    """No stored message to the address arrived in time."""


class ConfirmationLinkError(Exception):
    """A message did not hold exactly one confirmation link to the API under test."""


def inbound_bucket(ssm_prefix: str, account_id: str) -> str:
    """Name the stage's mail bucket, as `infra/staging_inbound_mail.tf` names it.

    Args:
        ssm_prefix: The isolation accounts' SSM path, whose first segment is the stage's resource prefix.
        account_id: The stage's AWS account.

    Returns:
        The bucket's name.
    """
    return f"{ssm_prefix.strip('/').split('/')[0]}-inbound-mail-{account_id}"


def run_address(domain: str, label: str) -> str:
    """Build the address one run is mailed at.

    Args:
        domain: The stage's mail domain.
        label: The run's own label.

    Returns:
        The address, in lower case as sink configurations normalize it.
    """
    return f"{MAILBOX}+{label}@{domain}".lower()


def _addressed_to(message: EmailMessage, address: str) -> bool:
    """Whether a message names an address in its `To` header.

    Args:
        message: The message.
        address: The address, in lower case.

    Returns:
        True when it does.
    """
    headers = [str(value) for value in message.get_all("To", [])]
    return any(found.lower() == address for _, found in getaddresses(headers))


def _read_message(s3: S3Client, bucket: str, key: str) -> EmailMessage | None:
    """Read and parse one stored message.

    Args:
        s3: A boto3 S3 client.
        bucket: The mail bucket.
        key: The message's key.

    Returns:
        The message, or `None` when it is larger than any confirmation email.
    """
    with s3.get_object(Bucket=bucket, Key=key)["Body"] as body:
        raw = body.read(MAX_MESSAGE_BYTES + 1)
    if len(raw) > MAX_MESSAGE_BYTES:
        return None
    return message_from_bytes(raw, policy=policy.default)


def wait_for_message(  # noqa: PLR0913
    s3: S3Client,
    bucket: str,
    address: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    interval: float = DEFAULT_INTERVAL,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> EmailMessage:
    """Poll the mail bucket until a message to an address arrives.

    Each stored message is read once. The bucket is listed at least once, and never again after
    the timeout.

    Args:
        s3: A boto3 S3 client.
        bucket: The mail bucket.
        address: The run's address.
        timeout: Seconds to wait.
        interval: Seconds between listings.
        clock: Returns monotonic seconds.
        sleep: Waits for a number of seconds.

    Returns:
        The message.

    Raises:
        MailNotReceivedError: When none arrived in time.
    """
    deadline = clock() + timeout
    seen: set[str] = set()
    paginator = s3.get_paginator("list_objects_v2")
    while True:
        for page in paginator.paginate(Bucket=bucket, Prefix=OBJECT_PREFIX):
            for item in page.get("Contents", []):
                key = item.get("Key", "")
                if not key or key in seen:
                    continue
                seen.add(key)
                message = _read_message(s3, bucket, key)
                if message is not None and _addressed_to(message, address.lower()):
                    return message
        if clock() + interval > deadline:
            msg = f"No message to this run's address after {timeout:.0f}s; {len(seen)} other message(s) were stored."
            raise MailNotReceivedError(msg)
        sleep(interval)


def confirmation_token(message: EmailMessage, api_base_url: str) -> SecretStr:
    """Take the token out of a confirmation email's link.

    Args:
        message: The confirmation email.
        api_base_url: The API under test, which the link must open.

    Returns:
        The token from the link's fragment.

    Raises:
        ConfirmationLinkError: When the text holds no such link, or several that differ.
    """
    part = message.get_body(preferencelist=("plain",))
    text = str(part.get_content()) if part is not None else ""
    api = urlsplit(api_base_url)
    links = [urlsplit(link) for link in _LINK.findall(text)]
    tokens = {
        link.fragment
        for link in links
        if (link.scheme, link.netloc, link.path) == (api.scheme, api.netloc, CONFIRMATION_PATH) and link.fragment
    }
    if len(tokens) != 1:
        msg = f"Expected one confirmation link to the API under test, found {len(tokens)} among {len(links)} link(s)."
        raise ConfirmationLinkError(msg)
    return SecretStr(tokens.pop())
