"""Behavior of `sanitize_markdown` against markup and script-bearing links."""

from __future__ import annotations

import time

import pytest

from app.domains.incidents.sanitize import is_safe_target, sanitize_markdown


@pytest.mark.parametrize(
    "body",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "<iframe src='https://evil.example'></iframe>",
        "<svg/onload=alert(1)>",
        "<a href='javascript:alert(1)'>x</a>",
    ],
)
def test_raw_html_never_survives(body: str) -> None:
    """Every raw tag comes out as entities, with no literal angle bracket left."""
    sanitized = sanitize_markdown(body)

    assert "<" not in sanitized
    assert ">" not in sanitized
    assert "&lt;" in sanitized


@pytest.mark.parametrize(
    "body",
    [
        "[click](javascript:alert(1))",
        "[click](JavaScript:alert(1))",
        "[click]( javascript:alert(1))",
        "[click](java&#9;script:alert(1))",
        "[click](javascript&#58;alert(1))",
        "[click](data:text/html;base64,PHNjcmlwdD4=)",
        "[click](vbscript:msgbox)",
        "![img](javascript:alert(1))",
        "[click](<javascript:alert(1)>)",
    ],
)
def test_unsafe_inline_link_targets_are_neutralised(body: str) -> None:
    """An inline link or image with a disallowed scheme points at `#` instead."""
    sanitized = sanitize_markdown(body)

    assert "](#" in sanitized
    assert "javascript:" not in sanitized.lower()
    assert "data:" not in sanitized
    assert "vbscript:" not in sanitized


def test_unsafe_reference_link_target_is_neutralised() -> None:
    """A reference-style definition with a disallowed scheme points at `#`."""
    sanitized = sanitize_markdown("See [the docs][d].\n\n[d]: javascript:alert(1)")

    assert sanitized.endswith("[d]: #")


def test_unsafe_autolink_is_dropped() -> None:
    """An autolink with a disallowed scheme is replaced outright."""
    assert sanitize_markdown("go <javascript:alert(1)> now") == "go # now"


def test_safe_markdown_is_kept() -> None:
    """Ordinary Markdown, safe links and safe autolinks come through unchanged."""
    body = "**Investigating** elevated errors. See [status](https://example.com/s?a=1) or <https://example.com>."

    assert sanitize_markdown(body) == body


def test_relative_and_mailto_targets_are_kept() -> None:
    """Relative paths, fragments and mailto links are allowed."""
    body = "[a](/incidents/1) [b](#top) [c](mailto:ops@example.com)"

    assert sanitize_markdown(body) == body


def test_ampersands_and_quotes_become_entities() -> None:
    """Characters that matter in HTML are escaped, which a Markdown renderer shows literally."""
    assert sanitize_markdown('R&D said "hi"') == "R&amp;D said &quot;hi&quot;"


@pytest.mark.parametrize(
    ("target", "safe"),
    [
        ("https://example.com", True),
        ("http://example.com", True),
        ("mailto:a@example.com", True),
        ("/relative", True),
        ("javascript:alert(1)", False),
        ("JAVASCRIPT:alert(1)", False),
        ("java\nscript:alert(1)", False),
        ("javascript&amp;#58;alert(1)", False),
        ("ftp://example.com", False),
    ],
)
def test_is_safe_target(target: str, *, safe: bool) -> None:
    """Only relative targets and http, https and mailto pass."""
    assert is_safe_target(target) is safe


@pytest.mark.parametrize("unit", ["](<", "](<a", "[a]: <", "\n[a]: <x"])
def test_adversarial_link_targets_finish_quickly(unit: str) -> None:
    """Long runs of unclosed link targets are sanitized in linear time, not polynomial."""
    body = unit * 50_000
    started = time.perf_counter()

    sanitize_markdown(body)

    assert time.perf_counter() - started < 1.0


def test_angle_bracketed_script_targets_are_neutralised() -> None:
    """A script target wrapped in angle brackets is replaced like a bare one."""
    assert sanitize_markdown("[a](<javascript:alert(1)>)") == "[a](#)"
