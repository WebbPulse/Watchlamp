"""The staging gate's origin-verify value stays rotated past the version old e2e traces exposed.

`origin_verify_version` is a counter, not the value: raising it makes the gate module write a fresh
value. From module 2.104.0 the counter is also in the authorizer's environment, so the same apply
retires every warm authorizer that still accepts the old value.
"""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

GATE_TF: Final = BACKEND_DIR.parent / "infra" / "staging_access_gate.tf"
EXPOSED_ORIGIN_VERIFY_VERSION: Final = 1
FIRST_MODULE_THAT_RECYCLES_THE_AUTHORIZER: Final = (2, 104, 0)


def test_the_origin_verify_value_is_rotated_past_the_exposed_version() -> None:
    match = re.search(r"^\s*origin_verify_version\s*=\s*(\d+)\s*$", GATE_TF.read_text(encoding="utf-8"), re.MULTILINE)

    assert match, "origin_verify_version is unset, so the gate falls back to the exposed version 1"
    assert int(match.group(1)) > EXPOSED_ORIGIN_VERIFY_VERSION


def test_the_gate_module_recycles_the_authorizer_on_rotation() -> None:
    match = re.search(r'^\s*version\s*=\s*"(\d+)\.(\d+)\.(\d+)"\s*$', GATE_TF.read_text(encoding="utf-8"), re.MULTILINE)

    assert match, "The gate module must be pinned to an exact version"
    assert tuple(int(part) for part in match.groups()) >= FIRST_MODULE_THAT_RECYCLES_THE_AUTHORIZER
