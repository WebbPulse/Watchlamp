"""The API may read the status page certificates in ACM, and nothing else there."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

STATUS_PAGES: Final = (BACKEND_DIR.parent / "infra" / "status_pages.tf").read_text(encoding="utf-8")


def test_acm_access_is_one_action_on_the_status_page_certificates() -> None:
    """The policy names `DescribeCertificate` alone, on the served and pending certificates."""
    policy = STATUS_PAGES.split('resource "aws_iam_role_policy" "api_status_certificates_reader"')[1]

    assert re.findall(r'"(acm:[^"]*)"', STATUS_PAGES) == ["acm:DescribeCertificate"]
    assert re.search(r"Resource\s*=\s*local\.status_certificate_arns\s", policy)
    arns = STATUS_PAGES.split("status_certificate_arns = concat(")[1].split("\n  )")[0]
    assert re.findall(r"module\.(\w+)\.certificate_arn", arns) == [
        "status_page_certificate",
        "status_page_pending_certificate",
    ]
    assert "*" not in arns
