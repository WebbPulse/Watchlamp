"""Which addresses no account may take, because their domain can never belong to anyone.

RFC 2606 reserves four top-level domains. Watchlamp's own synthetic accounts sit on one of
them in production, so refusing the lot keeps those accounts out of reach of every way to
gain an address, whether or not registration is open.
"""

from __future__ import annotations

from typing import Final

RESERVED_TOP_LEVEL_DOMAINS: Final = frozenset({"invalid", "test", "example", "localhost"})
"""The top-level domains RFC 2606 reserves, which no mailbox can exist under."""


def is_reserved_address(email: str) -> bool:
    """Tell whether an address sits under a reserved top-level domain.

    Args:
        email: The address, in any casing and with any surrounding space or trailing dot.

    Returns:
        Whether its domain is a reserved name or lies under one.
    """
    domain = email.strip().lower().rpartition("@")[2].rstrip(".")
    return domain.rpartition(".")[2] in RESERVED_TOP_LEVEL_DOMAINS
