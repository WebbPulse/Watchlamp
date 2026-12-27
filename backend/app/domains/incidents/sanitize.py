"""Make tenant-written Markdown safe to render on a public status page.

A tenant's update body is Markdown that a status page renders to HTML for anonymous
visitors, so nothing in it may reach the page as markup or as a script-bearing link. Raw
HTML is escaped into entities, which a Markdown renderer displays as the literal characters,
and every link or image target whose scheme is not on the allow-list is replaced.
"""

from __future__ import annotations

import html
import re
from typing import Final
from urllib.parse import urlsplit

SAFE_SCHEMES: Final = frozenset({"http", "https", "mailto"})
MAX_UNESCAPE_ROUNDS: Final = 5
NEUTRAL_TARGET: Final = "#"
"""What an unsafe link target is replaced with."""

_INLINE_TARGET: Final = re.compile(r"(\]\()\s*(<[^<>]*>|[^)\s]*)")
_REFERENCE_TARGET: Final = re.compile(r"^( {0,3}\[[^\]]+\]:[ \t]*)(<[^<>]*>|\S+)", re.MULTILINE)
_AUTOLINK: Final = re.compile(r"<([A-Za-z][A-Za-z0-9+.\-]*:[^<>\s]*)>")
_CONTROL: Final = re.compile(r"[\x00-\x20\x7f]+")


def is_safe_target(target: str) -> bool:
    """Report whether a link target is relative or uses an allowed scheme.

    Control characters and whitespace are dropped first, since browsers ignore them inside
    a scheme and a tab inside `javascript:` would otherwise slip through, and entities are decoded
    until stable so an encoded colon cannot hide one.

    Args:
        target: The raw link target, with any angle brackets removed.

    Returns:
        True for a relative target or one whose scheme is http, https or mailto.
    """
    decoded = target
    for _ in range(MAX_UNESCAPE_ROUNDS):
        unescaped = html.unescape(decoded)
        if unescaped == decoded:
            break
        decoded = unescaped
    scheme = urlsplit(_CONTROL.sub("", decoded)).scheme.lower()
    return not scheme or scheme in SAFE_SCHEMES


def _neutralise(match: re.Match[str]) -> str:
    """Keep a link's prefix and replace its target when the target is unsafe.

    Args:
        match: A match whose first group is the prefix and second the target.

    Returns:
        The prefix and either the original or the neutral target.
    """
    prefix, target = match.group(1), match.group(2)
    bare = target.removeprefix("<").removesuffix(">")
    return prefix + (target if is_safe_target(bare) else NEUTRAL_TARGET)


def _escape_autolink(match: re.Match[str]) -> str:
    """Escape an autolink, dropping it when its scheme is unsafe.

    Args:
        match: A `<scheme:...>` autolink.

    Returns:
        The escaped autolink, or the neutral target in its place.
    """
    target = match.group(1)
    if not is_safe_target(target):
        return NEUTRAL_TARGET
    return f"<{html.escape(target, quote=True)}>"


def sanitize_markdown(body: str) -> str:
    """Return Markdown that renders without raw HTML or unsafe links.

    Autolinks with an allowed scheme survive as autolinks; every other angle bracket,
    ampersand and quote becomes an entity, and inline and reference link targets with a
    disallowed scheme become `#`.

    Args:
        body: The Markdown the tenant wrote.

    Returns:
        The sanitized Markdown.
    """
    placeholders: list[str] = []

    def _hold(match: re.Match[str]) -> str:
        """Set a vetted autolink aside so the HTML escape leaves it intact.

        Args:
            match: The autolink.

        Returns:
            A placeholder token for it.
        """
        placeholders.append(_escape_autolink(match))
        return f"\x00{len(placeholders) - 1}\x00"

    held = _AUTOLINK.sub(_hold, body.replace("\x00", ""))
    escaped = html.escape(held, quote=True)
    linked = _REFERENCE_TARGET.sub(_neutralise, _INLINE_TARGET.sub(_neutralise, escaped))
    return re.sub(r"\x00(\d+)\x00", lambda match: placeholders[int(match.group(1))], linked)
