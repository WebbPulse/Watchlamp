"""The reserved org that owns Watchlamp's own monitors.

It exists only as an owner id on stored items: it has no members, API keys or alert sinks,
and `app.tenancy.current_org` refuses any credential bound to it.
"""

from typing import Final

SYSTEM_ORG_ID: Final = "watchlamp-system"
"""The reserved org id, the same in every environment and never a minted org id."""
