"""The envelope master key Terraform generates can never be rotated by an unplanned edit.

`infra/secrets.tf` generates the PurposeEnvelope master key through a write-only argument whose
version is pinned to 1. The app-secrets module takes no lifecycle guard from its caller, so this
test is the guard: a version bump, a changed generator or a moved resource address would mint a
new key and leave every sealed value unreadable.
"""

from __future__ import annotations

import re
from typing import Final

import pytest

from scripts.export_openapi import BACKEND_DIR

SECRETS_TF: Final = BACKEND_DIR.parent / "infra" / "secrets.tf"
ROTATION_WARNING: Final = (
    "Changing this rotates the envelope master key and makes every sealed monitor header value "
    "and sink token unreadable. It needs a planned re-seal migration, not an edit to infra/secrets.tf."
)
MODULE_BLOCK: Final = re.compile(r'^module\s+"secrets"\s*\{(?P<body>.*?)^\}', re.MULTILINE | re.DOTALL)
ENTRY_BLOCK: Final = re.compile(r"^\s*envelope-master\s*=\s*\{(?P<body>[^{}]*)\}", re.MULTILINE)
EXPECTED_SETTINGS: Final[dict[str, str]] = {
    "version": "1",
    "generate": "true",
    "generate_length": "64",
    "generate_special": "false",
}


def _envelope_master_settings(source: str) -> dict[str, str]:
    """Read the scalar settings of the `envelope-master` entry in the `secrets` module block.

    Args:
        source: The text of a Terraform file.

    Returns:
        Each `name = value` line of the entry, keyed by name, with the value as written.

    Raises:
        AssertionError: When the `secrets` module block or its `envelope-master` entry is missing.
    """
    module = MODULE_BLOCK.search(source)
    assert module, f'module "secrets" is gone from infra/secrets.tf. {ROTATION_WARNING}'
    entry = ENTRY_BLOCK.search(module.group("body"))
    assert entry, f'The envelope-master entry is gone from module "secrets". {ROTATION_WARNING}'
    return dict(re.findall(r"^\s*([A-Za-z_]+)\s*=\s*(\S.*?)\s*$", entry.group("body"), re.MULTILINE))


def _assert_pinned(source: str) -> None:
    """Assert the `envelope-master` entry still generates its key once, at version 1.

    Args:
        source: The text of a Terraform file.

    Raises:
        AssertionError: When the entry is missing or any pinned setting differs.
    """
    settings = _envelope_master_settings(source)
    for name, expected in EXPECTED_SETTINGS.items():
        assert settings.get(name) == expected, f"envelope-master {name} must stay {expected}. {ROTATION_WARNING}"


def test_the_envelope_master_key_is_generated_once_and_never_rotated() -> None:
    _assert_pinned(SECRETS_TF.read_text(encoding="utf-8"))


SAMPLE: Final = """module "secrets" {
  secrets = {
    envelope-master = {
      generate        = true
      generate_length = 64
      generate_special = false
      version         = 1
    }
  }
}
"""


@pytest.mark.parametrize(
    "edited",
    [
        SAMPLE.replace("version         = 1", "version         = 2"),
        SAMPLE.replace("generate        = true", "generate        = false"),
        SAMPLE.replace("generate_length = 64", "generate_length = 32"),
        SAMPLE.replace("envelope-master", "envelope-key"),
        SAMPLE.replace('module "secrets"', 'module "app_secrets"'),
    ],
)
def test_the_guard_flags_every_rotating_edit(edited: str) -> None:
    with pytest.raises(AssertionError, match="re-seal migration"):
        _assert_pinned(edited)


def test_the_guard_accepts_the_pinned_entry() -> None:
    _assert_pinned(SAMPLE)
