"""Tests that the suite never sees the AWS configuration of the shell that runs it."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final

import boto3
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

AMBIENT_PROFILE: Final = "ambient-profile"
"""A profile that exists only in the shell configuration this module fakes."""


@pytest.fixture(scope="module", autouse=True)
def ambient_shell(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Fake a developer's shell with a profile, keys, a region and an endpoint selected.

    The module scope puts it in place before the function-scoped environment fixture runs.

    Args:
        tmp_path_factory: The pytest temporary directory factory.

    Yields:
        Nothing; the shell's own environment is restored afterwards.
    """
    config: Path = tmp_path_factory.mktemp("aws") / "config"
    config.write_text(f"[default]\nregion = eu-west-1\n\n[profile {AMBIENT_PROFILE}]\nregion = eu-west-1\n")
    with pytest.MonkeyPatch.context() as shell:
        shell.setenv("AWS_CONFIG_FILE", str(config))
        shell.setenv("AWS_PROFILE", AMBIENT_PROFILE)
        shell.setenv("AWS_DEFAULT_PROFILE", AMBIENT_PROFILE)
        shell.setenv("AWS_ACCESS_KEY_ID", "ambient-key")
        shell.setenv("AWS_REGION", "eu-west-1")
        shell.setenv("AWS_ENDPOINT_URL", "http://ambient.invalid")
        yield


def test_a_session_ignores_the_shells_profile_and_region() -> None:
    """A default session finds no profile and uses the suite's region."""
    session = boto3.Session()

    assert session.available_profiles == []
    assert session.profile_name == "default"
    assert session.region_name == "us-west-2"


@pytest.mark.parametrize(
    "name", ["AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_REGION", "AWS_ENDPOINT_URL"]
)
def test_ambient_variables_are_cleared(name: str) -> None:
    """No `AWS_*` variable the shell exported is visible inside a test.

    Args:
        name: The environment variable.
    """
    assert name not in os.environ
