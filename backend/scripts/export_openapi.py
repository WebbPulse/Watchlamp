"""Export the OpenAPI document of every Watchlamp route to backend/openapi.json.

Run from backend/ whenever a route, schema or tag changes:
    uv run python scripts/export_openapi.py

`tests/test_openapi_export.py` fails until the regenerated file is committed, so the
committed document cannot drift from the served routes. The rendering is deterministic:
keys are sorted, the app is built from fixed settings rather than the environment, and the
servers block is a constant, so a diff only ever means a real change to the surface.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypedDict

BACKEND_DIR: Final = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

if TYPE_CHECKING:
    from collections.abc import Mapping


class Server(TypedDict):
    """One entry of the document's `servers` block.

    Attributes:
        url: The API base URL.
        description: Which environment serves it.
    """

    url: str
    description: str


TARGET: Final = BACKEND_DIR / "openapi.json"

SERVERS: Final[tuple[Server, ...]] = (
    {"url": "https://api.watchlamp.dev", "description": "Production"},
    {"url": "https://api.staging.watchlamp.dev", "description": "Staging"},
)

EXPORT_ENVIRONMENT: Final = "local"


def document() -> Mapping[str, object]:
    """Build the OpenAPI document of every registered domain, with the servers block attached.

    The app is imported and built inside the function so importing this module for its
    constants builds no routers.

    Returns:
        The OpenAPI document.
    """
    from app.settings import Settings  # noqa: PLC0415
    from app.wiring import build_app  # noqa: PLC0415

    app = build_app(settings=Settings(environment=EXPORT_ENVIRONMENT))
    schema: dict[str, object] = dict(app.openapi())
    schema["servers"] = [dict(server) for server in SERVERS]
    return schema


def render() -> str:
    """Render the document as the exact text written to the target file.

    Returns:
        The document as sorted, indented JSON with a trailing newline.
    """
    return json.dumps(document(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    """Write the rendered document to the target file.

    Returns:
        The process exit code, always 0.
    """
    TARGET.write_text(render(), encoding="utf-8")
    sys.stdout.write(f"wrote {TARGET} ({TARGET.stat().st_size} bytes)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
