"""Which requests a Watchlamp page load counts, for the shared page-budget harness.

The dashboard is still a shell that calls no API, and the harness fails a page that recorded
no request at all. Counting the web origin's own document and assets alongside the API host
gives the shell a request count and waterfall depth to report, and keeps the harness's
broken-measurement check meaningful: a load that fetched nothing from either host is broken.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from collections.abc import Callable

PREFLIGHT_METHOD = "OPTIONS"
"""The CORS preflight method, which is never part of a page's own work."""


def page_load_filter(api_base_url: str, web_base_url: str) -> Callable[[str, str], bool]:
    """Build a request filter that keeps calls to the API host or the web origin.

    Args:
        api_base_url: The API's base URL.
        web_base_url: The dashboard's base URL.

    Returns:
        A filter taking a request's method and URL, true for a request the load should count.
    """
    hosts = frozenset(host for host in (urlsplit(api_base_url).hostname, urlsplit(web_base_url).hostname) if host)

    def counts(method: str, url: str) -> bool:
        """Whether one request belongs to the page load.

        Args:
            method: The HTTP method.
            url: The request URL.

        Returns:
            True when the request went to the API host or the web origin and is not a preflight.
        """
        return method != PREFLIGHT_METHOD and urlsplit(url).hostname in hosts

    return counts
