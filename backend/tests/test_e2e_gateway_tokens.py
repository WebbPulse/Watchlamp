"""The deployed token checks: what counts as reaching the API and as being refused before it."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from e2e.gateway_tokens import reach_failure, refusal_failure, tampered

ROUTE = "GET /v1/monitors"
SERVED = {"X-WebbPulse-Route-Key": ROUTE}


@dataclass(frozen=True)
class Answer:
    """A canned response.

    Attributes:
        status_code: The status.
        headers: The headers.
    """

    status_code: int
    headers: dict[str, str] = field(default_factory=dict)


def test_tampering_changes_only_the_signature() -> None:
    assert tampered("head.claims.Abc") == "head.claims.Bbc"
    assert tampered("head.claims.xyz") == "head.claims.Ayz"


@pytest.mark.parametrize("token", ["", "opaque", "head.claims", "head.claims."])
def test_only_a_signed_jwt_can_be_tampered_with(token: str) -> None:
    with pytest.raises(ValueError, match="signed compact JWT"):
        tampered(token)


def test_a_valid_token_must_be_answered_200_by_the_api_itself() -> None:
    assert reach_failure(Answer(200, SERVED), ROUTE) is None
    assert reach_failure(Answer(200), ROUTE)
    assert reach_failure(Answer(401), ROUTE)
    assert reach_failure(Answer(401, SERVED), ROUTE)
    assert reach_failure(Answer(200, {"X-WebbPulse-Route-Key": "GET /"}), ROUTE)


@pytest.mark.parametrize(
    ("environment", "answer", "refused"),
    [
        ("production", Answer(401), True),
        ("production", Answer(403), False),
        ("staging", Answer(401), True),
        ("staging", Answer(403), True),
        ("production", Answer(200, SERVED), False),
        ("production", Answer(401, SERVED), False),
        ("staging", Answer(500), False),
    ],
)
def test_a_refusal_must_come_from_the_gateway(environment: str, answer: Answer, refused: bool) -> None:  # noqa: FBT001
    failure = refusal_failure(answer, ROUTE, "no token", environment)

    assert (failure is None) is refused
