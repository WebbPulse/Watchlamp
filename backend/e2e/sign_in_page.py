"""Where the dashboard's sign-in page lives and how a case recognises it."""

from __future__ import annotations

from typing import Final

SIGN_IN_PATH: Final = "/sign-in"
"""The route the dashboard's guard sends an anonymous visitor to."""

SIGN_IN_MARKER: Final = "[data-testid=page-sign-in]"
"""The element the sign-in page renders once the first session check has settled."""
