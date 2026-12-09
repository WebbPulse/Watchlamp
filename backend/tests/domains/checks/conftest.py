"""Fixtures for the checks domain tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests on asyncio only, the runtime the Lambda uses.

    Returns:
        The AnyIO backend name.
    """
    return "asyncio"
