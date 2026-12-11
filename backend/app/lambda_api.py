"""The API function's entrypoint, run by `run.sh` as `python -m app.lambda_api`.

One FastAPI application carrying every domain's routers, served by uvicorn under the
Lambda Web Adapter, for the `lambda-api` zip module's API function. Each domain's routers
are built on the first request that needs them (`app.lazy_domains`), which keeps importing
and routing every domain out of the cold start.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from webbpulse import composition

from app.lazy_domains import build_lazy_app
from app.settings import get_settings
from app.wiring import DOMAINS, SERVICE_NAME_TEMPLATE

if TYPE_CHECKING:
    from fastapi import FastAPI

API: Final = composition.Domain(name="api", title="Watchlamp API", service_name_template=SERVICE_NAME_TEMPLATE)
"""The API function's descriptor: its service name for logs and traces, and no routers."""


def _build(_served: composition.Domain) -> FastAPI:
    """Build every registered domain on one application, each on its first request.

    Args:
        _served: The API descriptor, unused because every domain is served.

    Returns:
        The built FastAPI application, with every domain pending.
    """
    return build_lazy_app(list(DOMAINS.values()), get_settings())


build, main = composition.domain_entrypoint(API, build=_build, settings=get_settings)


if __name__ == "__main__":
    main()
