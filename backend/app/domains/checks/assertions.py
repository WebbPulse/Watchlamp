"""Body assertions: keyword search and the supported JSONPath subset."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pydantic import JsonValue, TypeAdapter, ValidationError

if TYPE_CHECKING:
    from app.domains.checks.models import Assertion

JSON_VALUE: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
PATH_STEP = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\[(\d+)\]")


def _json_equal(left: JsonValue, right: JsonValue) -> bool:
    """Compare two JSON values without treating booleans as numbers.

    Args:
        left: The first value.
        right: The second value.

    Returns:
        True when the values are equal as JSON.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def resolve_json_path(document: JsonValue, path: str) -> tuple[bool, JsonValue]:
    """Walk a `$.name[index]` path through a JSON document.

    Args:
        document: The parsed JSON document.
        path: A path already validated against the supported subset.

    Returns:
        Whether the path exists, and the value there (`None` when it does not).
    """
    current = document
    for match in PATH_STEP.finditer(path):
        name, index = match.group(1), match.group(2)
        if name is not None:
            if not isinstance(current, dict) or name not in current:
                return False, None
            current = current[name]
        else:
            position = int(index)
            if not isinstance(current, list) or position >= len(current):
                return False, None
            current = current[position]
    return True, current


def evaluate_assertion(assertion: Assertion, body: bytes) -> str | None:
    """Evaluate a body assertion.

    Args:
        assertion: The keyword or JSONPath assertion.
        body: The response body, already capped in size.

    Returns:
        `None` when the assertion passes, otherwise why it failed.
    """
    if assertion.kind == "keyword":
        found = assertion.keyword.encode() in body
        if found is (assertion.match == "contains"):
            return None
        return f"body {'contains' if found else 'does not contain'} {assertion.keyword!r}"
    try:
        document = JSON_VALUE.validate_json(body)
    except ValidationError:
        return "body is not valid JSON"
    found, value = resolve_json_path(document, assertion.path)
    if not found:
        return f"{assertion.path} is not present"
    if assertion.checks_value and not _json_equal(value, assertion.equals):
        return f"{assertion.path} is {value!r}, expected {assertion.equals!r}"
    return None
