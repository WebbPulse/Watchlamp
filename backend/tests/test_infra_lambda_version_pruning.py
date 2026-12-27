"""The version pruner reaches every standalone Lambda function in its own region and can delete only versions."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

INFRA_DIR: Final = BACKEND_DIR.parent / "infra"


def _pruning_source() -> str:
    """Read the Terraform file that wires the pruner to the standalone functions.

    Returns:
        The file's text.
    """
    return (INFRA_DIR / "lambda_version_pruning.tf").read_text(encoding="utf-8")


def _pruned_function_names() -> set[str]:
    """List the function name locals the pruner is given.

    Returns:
        The local names, without their `local.` prefix.

    Raises:
        AssertionError: The file has no `pruned_function_names` list.
    """
    match = re.search(r"pruned_function_names\s*=\s*\[(.*?)\]", _pruning_source(), re.DOTALL)
    assert match, "pruned_function_names not found"
    return set(re.findall(r"local\.(\w+)", match.group(1)))


def _standalone_functions() -> dict[str, bool]:
    """Find every function built from the `lambda-function` module.

    Returns:
        Each function name local, mapped to whether the function runs in us-east-1.
    """
    functions: dict[str, bool] = {}
    for path in INFRA_DIR.glob("*.tf"):
        for block in re.findall(
            r'^module "\w+" \{\n.*?^\}$', path.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
        ):
            if '//modules/lambda-function"' not in block:
                continue
            name = re.search(r"^\s*function_name\s*=\s*local\.(\w+)\s*$", block, re.MULTILINE)
            assert name, f"a lambda-function module in {path.name} does not name its function with a local"
            functions[name.group(1)] = "aws.use1" in block
    return functions


def test_every_standalone_function_in_the_pruner_region_is_pruned() -> None:
    """A new standalone function left off the list would pile up versions unnoticed."""
    in_region = {name for name, in_us_east_1 in _standalone_functions().items() if not in_us_east_1}

    assert {"check_worker_function_name", "status_renderer_function_name"} <= in_region
    assert _pruned_function_names() == in_region


def test_the_pruner_can_delete_only_qualified_versions() -> None:
    """Without the version qualifier the grant would allow deleting a whole function."""
    statement = re.search(r'Sid\s*=\s*"DeleteQualifiedVersionsOnly".*?\}', _pruning_source(), re.DOTALL)

    assert statement
    assert _pruning_source().count("lambda:DeleteFunction") == 1
    assert re.search(r'Resource\s*=\s*\[for arn in local\.pruned_function_arns : "\$\{arn\}:\*"\]', _pruning_source())
