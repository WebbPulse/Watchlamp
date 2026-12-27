"""Inbound mail exists on staging only, takes one mailbox, and only SES writes and e2e reads it."""

from __future__ import annotations

import re
from typing import Final

from e2e.inbound_mail import MAILBOX, OBJECT_PREFIX, inbound_bucket
from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"
SOURCE: Final = (INFRA_DIR / "staging_inbound_mail.tf").read_text(encoding="utf-8")
STAGING_COUNT: Final = "count = local.inbound_mail_enabled ? 1 : 0"


def _blocks() -> dict[str, str]:
    """Cut the file into its resource and module blocks.

    Returns:
        Each block's text, keyed by its type and labels.
    """
    found = re.finditer(r"^((?:resource|module) [^{]+?) \{\n.*?^\}$", SOURCE, re.MULTILINE | re.DOTALL)
    return {match.group(1).replace('"', ""): match.group(0) for match in found}


def _local(name: str) -> str:
    """Read one local's expression.

    Args:
        name: The local's name.

    Returns:
        The text right of its equals sign.
    """
    match = re.search(rf"^  {name}\s*= (.+)$", SOURCE, re.MULTILINE)
    assert match, f"local {name} not found"
    return match.group(1)


def test_everything_is_counted_on_staging() -> None:
    blocks = _blocks()

    assert _local("inbound_mail_enabled") == 'var.environment == "staging"'
    assert len(blocks) == 6
    assert [name for name, text in blocks.items() if STAGING_COUNT not in text] == []


def test_the_reader_uses_the_names_terraform_gives() -> None:
    bucket = _local("inbound_mail_bucket_name").strip('"')
    bucket = bucket.replace("${local.prefix}", "watchlamp-staging")
    bucket = bucket.replace("${data.aws_caller_identity.current.account_id}", "123456789012")

    assert inbound_bucket("/watchlamp-staging/e2e/isolation", "123456789012") == bucket
    assert _local("inbound_mail_object_prefix") == f'"{OBJECT_PREFIX}"'
    assert _local("inbound_mail_local_part") == f'"{MAILBOX}"'


def test_the_rule_accepts_only_the_one_mailbox() -> None:
    rule = _blocks()["resource aws_ses_receipt_rule inbound_mail"]

    assert _local("inbound_mail_address") == '"${local.inbound_mail_local_part}@${local.environment_domain}"'
    assert re.search(r"recipients\s*= \[local\.inbound_mail_address\]", rule)


def test_only_this_accounts_receipt_rule_may_write_and_mail_expires_in_a_day() -> None:
    bucket = _blocks()["module inbound_mail_bucket"]

    assert bucket.count('Effect    = "Allow"') == 1
    assert 'Principal = { Service = "ses.amazonaws.com" }' in bucket
    assert 'Action    = "s3:PutObject"' in bucket
    assert re.search(r'"aws:SourceAccount"\s*= data\.aws_caller_identity\.current\.account_id', bucket)
    assert re.search(r'"aws:SourceArn"\s*= local\.inbound_mail_rule_arn', bucket)
    assert re.search(r"\bexpiration_days\s*= 1\b", bucket)


def test_the_e2e_role_only_reads_the_mail_prefix() -> None:
    policy = _blocks()["resource aws_iam_role_policy github_actions_inbound_mail_read"]

    assert re.findall(r'"(s3:[A-Z]\w+)"', policy) == ["s3:ListBucket", "s3:GetObject"]
    assert '"s3:prefix" = ["${local.inbound_mail_object_prefix}*"]' in policy
    assert 'Resource = ["${local.inbound_mail_bucket_arn}/${local.inbound_mail_object_prefix}*"]' in policy


def test_the_extra_send_grant_is_empty_off_staging() -> None:
    grant = re.search(r"inbound_mail_recipient_identity_arns = (.+?)^  \] : \[\]$", SOURCE, re.MULTILINE | re.DOTALL)

    assert grant
    assert grant.group(1).startswith("local.inbound_mail_enabled ? [")
    assert "identity/${local.inbound_mail_local_part}+*@${local.environment_domain}" in grant.group(1)
