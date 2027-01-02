"""The API as a local stack serves it, with the gateway's token check done in process.

On a deployed stage the gateway verifies every access token before the function runs. A local
stack has no gateway, so this factory adds that one check around the same application. It lives
beside the e2e suite because the deployed package carries `app` and nothing from here, and it
refuses to build anything unless the settings say local.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final

from webbpulse.identity import LocalAuthorizerMiddleware

from app.domains.identity.router import build_identity_settings
from app.settings import get_settings
from app.wiring import build_app

if TYPE_CHECKING:
    from fastapi import FastAPI

LOCAL_ENVIRONMENT: Final = "local"
"""The one environment this application is built for."""

LAMBDA_FUNCTION_ENV: Final = "AWS_LAMBDA_FUNCTION_NAME"
"""The variable Lambda sets in every function, whatever the deployment calls its environment."""


def build() -> FastAPI:
    """Build the local application.

    Returns:
        The application with the in-process token check around it.

    Raises:
        RuntimeError: When the environment is not local, or the process is a Lambda function.
    """
    settings = get_settings()
    if settings.environment != LOCAL_ENVIRONMENT or os.environ.get(LAMBDA_FUNCTION_ENV):
        msg = "The in-process token check is only for a local stack; a deployed API is authorized by its gateway."
        raise RuntimeError(msg)
    app = build_app(settings=settings)
    app.add_middleware(
        LocalAuthorizerMiddleware, settings=build_identity_settings(settings), environment=settings.environment
    )
    return app
