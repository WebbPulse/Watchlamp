"""Which request headers a check can put on the wire."""

import re
from collections.abc import Mapping
from typing import Final

HEADER_NAME: Final = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
HEADER_VALUE: Final = re.compile(r"(?![\t ])[\t\x20-\x7e]*(?<![\t ])")


def header_problems(headers: Mapping[str, str]) -> dict[str, str]:
    """Say what is wrong with each header that no HTTP request can carry.

    Args:
        headers: The headers, by name.

    Returns:
        The problem of each header that cannot be sent, by name. A problem never quotes the
        header's value, which may be a secret.
    """
    problems: dict[str, str] = {}
    for name, value in headers.items():
        if not HEADER_NAME.fullmatch(name):
            problems[name] = f"the header name {name!r} may only use letters, digits and !#$%&'*+-.^_`|~"
        elif not HEADER_VALUE.fullmatch(value):
            problems[name] = (
                f"the value of header {name!r} must be plain ASCII on one line, without spaces at either end"
            )
    return problems
