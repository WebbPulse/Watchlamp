"""The backend deploy names an unpublished deploy value before any job of it calls AWS."""

from __future__ import annotations

import re
from typing import Final

from scripts.export_openapi import BACKEND_DIR

DEPLOY_WORKFLOW: Final = BACKEND_DIR.parent / ".github" / "workflows" / "deploy-backend.yml"
GUARD: Final = "uses: WebbPulse/.github/actions/require-deploy-values@"
CREDENTIALS: Final = "uses: aws-actions/configure-aws-credentials@"
ROLE: Final = "role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}"


def _jobs() -> dict[str, list[str]]:
    """Split the deploy workflow into its jobs.

    Returns:
        Each job's steps as text, by job id. A job that calls a reusable workflow has none.
    """
    jobs = DEPLOY_WORKFLOW.read_text(encoding="utf-8").split("\njobs:\n", maxsplit=1)[1]
    parts = re.split(r"^  ([a-z][a-z0-9-]*):\n", jobs, flags=re.MULTILINE)[1:]
    return {
        name: re.split(r"^      - ", body, flags=re.MULTILINE)[1:]
        for name, body in zip(parts[::2], parts[1::2], strict=True)
    }


def test_the_guard_runs_directly_before_every_credentials_step() -> None:
    guarded = {
        name: [
            index > 0 and GUARD in steps[index - 1] and ROLE in steps[index - 1] and "if:" not in steps[index - 1]
            for index, step in enumerate(steps)
            if CREDENTIALS in step
        ]
        for name, steps in _jobs().items()
        if any(CREDENTIALS in step for step in steps)
    }

    assert guarded == {"stage-confirmer-zip": [True], "worker-smoke": [True]}


def test_an_enabled_deploy_checks_the_role_and_the_bucket_before_the_build() -> None:
    guards = [step for step in _jobs()["zip-gate"] if GUARD in step]

    assert len(guards) == 1
    assert "if: steps.values.outputs.enabled == 'true'" in guards[0]
    assert ROLE in guards[0]
    assert "vars.LAMBDA_ARTIFACT_BUCKET=${{ vars.LAMBDA_ARTIFACT_BUCKET }}" in guards[0]
