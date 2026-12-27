"""The API access log records route templates, never the raw path or query a caller sent."""

from __future__ import annotations

import re

from scripts.export_openapi import BACKEND_DIR


def test_the_access_log_records_the_route_and_not_the_raw_path() -> None:
    """A secret someone puts in a URL, an old confirmation link included, never reaches the log."""
    source = (BACKEND_DIR.parent / "infra" / "apigateway.tf").read_text(encoding="utf-8")

    assert "$context.routeKey" in source
    assert not re.search(r"\$context\.path\b", source)
