"""Tests for the OpenAPI document the e2e suite derives its cases from."""

from __future__ import annotations

import os

from e2e.conftest import SCHEMA_ONLY_PATHS, e2e_openapi_document


def test_document_declares_the_api_without_documentation_paths() -> None:
    """The document carries the product's routes and none of FastAPI's own docs paths."""
    document = e2e_openapi_document()
    paths = document["paths"]
    assert isinstance(paths, dict)
    assert "/v1/monitors" in paths
    assert "/api/auth/login" in paths
    assert SCHEMA_ONLY_PATHS.isdisjoint(paths)


def test_document_build_leaves_no_offline_identity_settings_behind() -> None:
    """Building the document restores the environment, so later tests see their own."""
    before = os.environ.get("IDENTITY_ISSUER")
    e2e_openapi_document()
    assert os.environ.get("IDENTITY_ISSUER") == before
