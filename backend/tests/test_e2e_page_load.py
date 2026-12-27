"""Tests for the request filter the e2e page-load budget records with."""

from __future__ import annotations

import pytest

from e2e.page_load import page_load_filter

API = "https://api.staging.watchlamp.dev"
WEB = "https://staging.watchlamp.dev"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", f"{WEB}/"),
        ("GET", f"{WEB}/assets/index.js"),
        ("GET", f"{API}/v1/monitors"),
        ("POST", f"{API}/v1/monitors?limit=5"),
    ],
)
def test_requests_to_the_web_origin_or_the_api_count(method: str, url: str) -> None:
    """The dashboard's document, its assets and its API calls are all part of the load.

    Args:
        method: The request method.
        url: The request URL.
    """
    assert page_load_filter(API, WEB)(method, url)


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("OPTIONS", f"{API}/v1/monitors"),
        ("GET", "https://fonts.example.com/font.woff2"),
        ("GET", "https://status.staging.watchlamp.dev/status.json"),
    ],
)
def test_preflights_and_other_hosts_do_not_count(method: str, url: str) -> None:
    """CORS preflights and third-party or sibling hosts are not part of the load.

    Args:
        method: The request method.
        url: The request URL.
    """
    assert not page_load_filter(API, WEB)(method, url)
