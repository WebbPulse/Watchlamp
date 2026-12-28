"""The deployed token checks: what counts as reaching the API and as being refused before it."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from webbpulse.identity.api_keys import is_api_key

from e2e.gateway_tokens import (
    UNKNOWN_API_KEY,
    UNKNOWN_ID,
    key_check_failure,
    reach_failure,
    refusal_failure,
    refusal_failures,
    tampered,
)
from e2e.isolation_tenants import GUARDED_ROUTES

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
    ("answer", "refused"),
    [
        (Answer(401), True),
        (Answer(403), True),
        (Answer(200, SERVED), False),
        (Answer(401, SERVED), False),
        (Answer(403, SERVED), False),
        (Answer(500), False),
    ],
)
def test_a_refusal_must_come_from_the_gateway(answer: Answer, refused: bool) -> None:  # noqa: FBT001
    failure = refusal_failure(answer, ROUTE, "no token")

    assert (failure is None) is refused


@pytest.mark.parametrize(
    ("answer", "judged"),
    [
        (Answer(401, SERVED), True),
        (Answer(401), False),
        (Answer(403), False),
        (Answer(200, SERVED), False),
    ],
)
def test_an_unknown_api_key_must_be_refused_by_the_api_itself(answer: Answer, judged: bool) -> None:  # noqa: FBT001
    assert (key_check_failure(answer, ROUTE) is None) is judged


def test_the_unknown_key_has_the_shape_the_api_reads_as_a_key() -> None:
    assert is_api_key(UNKNOWN_API_KEY)


@dataclass
class OpenGateway:
    """A gateway that refuses everything except the routes left open.

    Attributes:
        open_paths: The paths it lets through to the API.
        sent: Every method and path requested, in order.
    """

    open_paths: frozenset[str] = frozenset()
    sent: list[tuple[str, str]] = field(default_factory=list)

    def request(self, method: str, path: str) -> Answer:
        """Answer one request.

        Args:
            method: The HTTP method.
            path: The path.

        Returns:
            A 404 from the API on an open path, otherwise the gateway's 401.
        """
        self.sent.append((method, path))
        return Answer(404, {"X-WebbPulse-Route-Key": f"{method} {path}"}) if path in self.open_paths else Answer(401)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/monitors/{monitor_id}"),
        ("GET", "/v1/monitors/{monitor_id}/uptime"),
        ("POST", "/v1/alert-sinks/{sink_id}/recipients/resend"),
    ],
)
def test_an_item_or_action_route_open_to_a_bad_token_is_reported(method: str, path: str) -> None:
    sent_path = path.replace("{monitor_id}", UNKNOWN_ID).replace("{sink_id}", UNKNOWN_ID)
    gateway = OpenGateway(frozenset({sent_path}))

    failures = refusal_failures(gateway, GUARDED_ROUTES, "a tampered token")

    assert len(failures) == 1
    assert failures[0].startswith(f"{method} {path} answered 404 to a tampered token")


def test_a_gateway_refusing_every_route_passes_without_a_template_left_in_a_path() -> None:
    gateway = OpenGateway()

    assert refusal_failures(gateway, GUARDED_ROUTES, "no token") == ()
    assert len(gateway.sent) == len(GUARDED_ROUTES)
    assert not [path for _method, path in gateway.sent if "{" in path]
