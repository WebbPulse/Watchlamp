"""The Linear sink's GraphQL mapping, response classification and OAuth helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from app.domains.alerts.linear import (
    LINEAR_AUTHORIZE_URL,
    LINEAR_OAUTH_GRANT_URL,
    TITLE_MAX_LENGTH,
    LinearOperation,
    LinearSinkConfig,
    build_authorize_url,
    build_comment_request,
    build_create_issue_request,
    build_find_issue_request,
    build_issue_description,
    build_resolve_request,
    build_token_exchange_request,
    build_token_refresh_request,
    issue_install_state,
    parse_linear_response,
    parse_token_response,
    verify_install_state,
)
from tests.domains.alerts.conftest import make_event

NOW = datetime(2026, 12, 9, 8, 0, 0, tzinfo=UTC)
NOW_UNIX = int(NOW.timestamp())
CONFIG = LinearSinkConfig(
    team_id="team-1",
    completed_state_id="state-done",
    app_base_url="https://app.watchlamp.dev/",
    label_ids=("label-1", "label-2"),
)
ISSUE = {"id": "iss-1", "identifier": "ENG-42", "url": "https://linear.app/acme/issue/ENG-42"}
ISSUED_ACCESS = "at-1"
ISSUED_REFRESH = "rt-1"
STATE_KEY = "state-signing-secret"


def body(payload: object) -> bytes:
    """Serialise a response body.

    Args:
        payload: The JSON value.

    Returns:
        The encoded body.
    """
    return json.dumps(payload).encode()


def test_create_request_maps_the_event_onto_issue_create() -> None:
    """Title, team, labels and priority come from the event and the tenant's routing."""
    request = build_create_issue_request(make_event(), CONFIG)
    issue = request["variables"]["issue"]
    assert request["operationName"] == "WatchlampCreateIssue"
    assert "issueCreate(input: $issue)" in request["query"]
    assert "attachmentCreate(input: $attachment)" in request["query"]
    assert issue["teamId"] == "team-1"
    assert issue["title"] == "api.example.com is down"
    assert issue["priority"] == 1
    assert issue["labelIds"] == ["label-1", "label-2"]
    assert uuid.UUID(issue["id"]).version == 4


@pytest.mark.parametrize(("severity", "priority"), [("critical", 1), ("error", 2), ("warning", 3), ("info", 4)])
def test_default_priority_mapping(severity: str, priority: int) -> None:
    """Each severity maps onto Linear's urgent-to-low scale."""
    event = make_event().model_copy(update={"severity": severity})
    assert build_create_issue_request(event, CONFIG)["variables"]["issue"]["priority"] == priority


def test_priority_mapping_is_configurable() -> None:
    """A tenant can override the mapping, and unmapped severities get no priority."""
    config = LinearSinkConfig(
        team_id="t", completed_state_id="s", app_base_url="https://app.watchlamp.dev", priority_map={"critical": 2}
    )
    assert build_create_issue_request(make_event(), config)["variables"]["issue"]["priority"] == 2
    info = make_event().model_copy(update={"severity": "info"})
    assert build_create_issue_request(info, config)["variables"]["issue"]["priority"] == 0


def test_retried_trigger_reuses_issue_id_and_dedup_url() -> None:
    """Every attempt for one incident carries the same issue id and attachment URL."""
    first = build_create_issue_request(make_event(), CONFIG)["variables"]
    retry = build_create_issue_request(make_event(summary="api.example.com is still down"), CONFIG)["variables"]
    assert first["issue"]["id"] == retry["issue"]["id"]
    assert first["attachment"] == retry["attachment"]
    assert first["attachment"]["issueId"] == first["issue"]["id"]
    assert first["attachment"]["url"] == "https://app.watchlamp.dev/orgs/org1/incidents/org1%3Amon1%3Ainc1"


def test_different_incidents_get_different_issue_ids() -> None:
    """Another dedup key or org yields another issue id."""
    base = build_create_issue_request(make_event(), CONFIG)["variables"]["issue"]["id"]
    other_key = make_event().model_copy(update={"dedup_key": "org1:mon1:inc2"})
    other_org = make_event().model_copy(update={"org_id": "org2"})
    assert build_create_issue_request(other_key, CONFIG)["variables"]["issue"]["id"] != base
    assert build_create_issue_request(other_org, CONFIG)["variables"]["issue"]["id"] != base


def test_find_request_queries_by_the_dedup_url() -> None:
    """The lookup asks for attachments at the same URL the create attaches."""
    find = build_find_issue_request(make_event("resolve"), CONFIG)
    create = build_create_issue_request(make_event(), CONFIG)
    assert "attachmentsForURL(url: $url)" in find["query"]
    assert find["variables"]["url"] == create["variables"]["attachment"]["url"]


def test_description_is_markdown_with_details_links_and_dedup_key() -> None:
    """The description lists severity, links and details, and ends with the dedup key."""
    description = build_issue_description(make_event())
    assert "- **Severity:** critical" in description
    assert "- **Triggered at:** 2026-12-09T07:04:24.546Z" in description
    assert "- [Incident](<https://app.watchlamp.dev/incidents/inc1>)" in description
    assert "- **status\\_code:** 503" in description
    assert description.endswith("Watchlamp incident `org1:mon1:inc1`")


def test_description_escapes_markdown_in_untrusted_text() -> None:
    """Markdown in a summary cannot inject links or headings."""
    description = build_issue_description(make_event(summary="# [click](https://evil.example)\nboom"))
    first_line = description.splitlines()[0]
    assert first_line == "\\# \\[click\\]\\(https://evil\\.example\\) boom"


def test_long_summary_is_truncated_into_a_single_line_title() -> None:
    """A long or multi-line summary becomes a title of at most 255 characters."""
    title = build_create_issue_request(make_event(summary="z\n" * 500), CONFIG)["variables"]["issue"]["title"]
    assert len(title) == TITLE_MAX_LENGTH
    assert title.endswith("…")
    assert "\n" not in title


def test_resolve_request_comments_and_moves_to_the_completed_state() -> None:
    """Resolving comments on the issue and sets the configured completed state."""
    request = build_resolve_request(make_event("resolve"), "iss-1", CONFIG)
    variables = request["variables"]
    assert "commentCreate(input: $comment)" in request["query"]
    assert "issueUpdate(id: $issueId, input: $update)" in request["query"]
    assert variables["issueId"] == "iss-1"
    assert variables["update"] == {"stateId": "state-done"}
    assert variables["comment"]["issueId"] == "iss-1"
    assert variables["comment"]["body"].startswith("**Resolved** at 2026-12-09T07:04:24.546Z")


def test_comment_ids_are_stable_per_event_and_distinct_across_events() -> None:
    """A retried update repeats its comment id; a different update does not."""
    ack = build_comment_request(make_event("acknowledge"), "iss-1")["variables"]["comment"]
    ack_retry = build_comment_request(make_event("acknowledge"), "iss-1")["variables"]["comment"]
    resolve = build_resolve_request(make_event("resolve"), "iss-1", CONFIG)["variables"]["comment"]
    assert ack["id"] == ack_retry["id"]
    assert ack["id"] != resolve["id"]
    assert ack["body"].startswith("**Acknowledged**")


def test_create_success_returns_the_issue() -> None:
    """A successful issueCreate yields the issue id, key and URL."""
    response = {"data": {"issueCreate": {"success": True, "issue": ISSUE}, "attachmentCreate": {"success": True}}}
    result = parse_linear_response("create_issue", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_id == "iss-1"
    assert result.issue_identifier == "ENG-42"
    assert result.issue_url == ISSUE["url"]


def test_create_succeeds_even_when_the_attachment_failed() -> None:
    """The issue exists, so the delivery counts; its fixed id still blocks a duplicate."""
    response = {
        "data": {"issueCreate": {"success": True, "issue": ISSUE}, "attachmentCreate": None},
        "errors": [{"message": "boom", "extensions": {"code": "INTERNAL_SERVER_ERROR"}}],
    }
    result = parse_linear_response("create_issue", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_id == "iss-1"


def test_find_returns_the_existing_issue() -> None:
    """A lookup that matches yields the issue."""
    response = {"data": {"attachmentsForURL": {"nodes": [{"issue": ISSUE}]}}}
    result = parse_linear_response("find_issue", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_id == "iss-1"


def test_find_with_no_match_is_success_without_an_issue() -> None:
    """A lookup that matches nothing tells the caller to create."""
    response = {"data": {"attachmentsForURL": {"nodes": []}}}
    result = parse_linear_response("find_issue", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_id is None


def test_resolve_success_reads_issue_update() -> None:
    """Resolve succeeds when the state change lands, even if the comment was a duplicate."""
    response = {
        "data": {"commentCreate": None, "issueUpdate": {"success": True, "issue": ISSUE}},
        "errors": [{"message": "Entity already exists", "extensions": {"code": "INVALID_INPUT"}}],
    }
    result = parse_linear_response("resolve", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_id == "iss-1"


def test_comment_success_reads_the_comment_issue() -> None:
    """A comment yields the issue it was posted on."""
    response = {"data": {"commentCreate": {"success": True, "comment": {"id": "c1", "issue": ISSUE}}}}
    result = parse_linear_response("comment", 200, body(response), {})
    assert result.outcome == "success"
    assert result.issue_url == ISSUE["url"]


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (401, None, "unauthenticated"),
        (400, "AUTHENTICATION_ERROR", "unauthenticated"),
        (200, "authentication error", "unauthenticated"),
        (403, None, "forbidden"),
        (200, "FORBIDDEN", "forbidden"),
        (400, "INVALID_INPUT", "invalid_input"),
        (200, "GRAPHQL_VALIDATION_FAILED", "invalid_input"),
        (400, "SOMETHING_ELSE", "rejected"),
        (404, None, "rejected"),
    ],
)
def test_auth_and_input_errors_are_permanent(status: int, code: str | None, error: str) -> None:
    """Bad tokens, missing access and invalid input never succeed on retry."""
    extensions = {"code": code} if code else {}
    response = {"data": None, "errors": [{"message": "nope", "extensions": extensions}]}
    result = parse_linear_response("create_issue", status, body(response), {})
    assert result.outcome == "permanent_failure"
    assert result.error == error
    assert result.error_message == "nope"


def test_null_mutation_field_with_errors_is_classified_by_the_errors() -> None:
    """Linear's usual failure shape, a null field beside its error, reads the error."""
    response = {
        "data": {"issueCreate": None, "attachmentCreate": None},
        "errors": [{"message": "teamId must be a UUID", "extensions": {"type": "invalid input"}}],
    }
    result = parse_linear_response("create_issue", 200, body(response), {})
    assert result.outcome == "permanent_failure"
    assert result.error == "invalid_input"
    assert result.error_message == "teamId must be a UUID"


def test_unsuccessful_mutation_without_errors_is_retryable() -> None:
    """`success: false` with no error says nothing permanent, and the fixed ids make a retry safe."""
    response = {"data": {"issueUpdate": {"success": False, "issue": None}}}
    result = parse_linear_response("resolve", 200, body(response), {})
    assert result.outcome == "retryable_failure"
    assert result.error == "unexpected_status"


def test_429_honours_retry_after() -> None:
    """A 429 is retryable after the Retry-After delay."""
    result = parse_linear_response("create_issue", 429, b"", {"retry-after": "30"}, now=NOW)
    assert result.outcome == "retryable_failure"
    assert result.error == "rate_limited"
    assert result.retry_after == 30


def test_ratelimited_code_reads_linear_reset_headers() -> None:
    """Linear's RATELIMITED error waits until the later reset header, rounded up."""
    reset_ms = (NOW_UNIX + 45) * 1000 + 1
    headers = {"X-RateLimit-Requests-Reset": str((NOW_UNIX + 10) * 1000), "x-ratelimit-complexity-reset": str(reset_ms)}
    response = {"errors": [{"message": "Rate limit exceeded", "extensions": {"code": "RATELIMITED"}}]}
    result = parse_linear_response("comment", 400, body(response), headers, now=NOW)
    assert result.outcome == "retryable_failure"
    assert result.error == "rate_limited"
    assert result.retry_after == 46


def test_rate_limit_without_headers_leaves_backoff_to_the_caller() -> None:
    """No usable header means no explicit delay."""
    result = parse_linear_response("comment", 429, b"", {"X-RateLimit-Requests-Reset": "soon"}, now=NOW)
    assert result.retry_after is None


@pytest.mark.parametrize("status", [500, 502, 503, 504, 408])
def test_server_errors_are_retryable(status: int) -> None:
    """5xx and request timeouts retry."""
    result = parse_linear_response("create_issue", status, b"<html>", {})
    assert result.outcome == "retryable_failure"
    assert result.error == "server_error"
    assert result.retry_after is None


def test_internal_error_code_on_200_is_retryable() -> None:
    """A GraphQL internal error with no data is retried."""
    response = {"data": None, "errors": [{"message": "oops", "extensions": {"code": "INTERNAL_SERVER_ERROR"}}]}
    result = parse_linear_response("create_issue", 200, body(response), {})
    assert result.outcome == "retryable_failure"
    assert result.error == "server_error"


@pytest.mark.parametrize(
    ("operation", "raw"),
    [
        ("create_issue", b"not json"),
        ("create_issue", b'{"data": {"issueCreate": {"success": true, "issue": {"id": "x"}}}}'),
        ("find_issue", b'{"data": {"attachmentsForURL": null}}'),
        ("comment", b"[]"),
    ],
)
def test_malformed_200_is_retryable(operation: LinearOperation, raw: bytes) -> None:
    """A 200 that does not parse retries; the fixed ids make that safe."""
    result = parse_linear_response(operation, 200, raw, {})
    assert result.outcome == "retryable_failure"
    assert result.error == "malformed_response"


@pytest.mark.parametrize("status", [101, 301])
def test_unexpected_statuses_are_retryable(status: int) -> None:
    """Anything outside the contract retries rather than being dropped."""
    result = parse_linear_response("create_issue", status, b"", {})
    assert result.outcome == "retryable_failure"
    assert result.error == "unexpected_status"


def test_authorize_url_installs_as_the_app() -> None:
    """The consent URL carries client, redirect, scopes, state and actor=app."""
    url = build_authorize_url("client-1", "https://api.watchlamp.dev/linear/callback", "st.sig")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == LINEAR_AUTHORIZE_URL
    assert parse_qs(parts.query) == {
        "client_id": ["client-1"],
        "redirect_uri": ["https://api.watchlamp.dev/linear/callback"],
        "response_type": ["code"],
        "scope": ["read,write"],
        "state": ["st.sig"],
        "actor": ["app"],
    }


def test_authorize_url_requires_a_scope() -> None:
    """An empty scope list is refused."""
    with pytest.raises(ValueError, match="scope"):
        build_authorize_url("c", "https://x.example/cb", "s", scopes=())


def test_state_round_trips() -> None:
    """A freshly issued state verifies and returns its org."""
    state = issue_install_state(STATE_KEY, "org1", NOW_UNIX, nonce="n1")
    verification = verify_install_state(state, STATE_KEY, NOW_UNIX + 60)
    assert verification.result == "valid"
    assert verification.claims is not None
    assert verification.claims.org_id == "org1"
    assert verification.claims.nonce == "n1"
    assert verification.claims.issued_at == NOW_UNIX


def test_states_get_random_nonces() -> None:
    """Two states for one org at one moment differ."""
    assert issue_install_state(STATE_KEY, "org1", NOW_UNIX) != issue_install_state(STATE_KEY, "org1", NOW_UNIX)


def test_state_signed_with_another_secret_is_rejected() -> None:
    """A state not signed by our secret fails."""
    state = issue_install_state("other-secret", "org1", NOW_UNIX)
    assert verify_install_state(state, STATE_KEY, NOW_UNIX).result == "signature_mismatch"


def test_tampered_state_is_rejected() -> None:
    """Swapping the payload of a valid state breaks its signature."""
    original = issue_install_state(STATE_KEY, "org1", NOW_UNIX, nonce="n1")
    forged_payload = issue_install_state("x", "org2", NOW_UNIX, nonce="n1").split(".")[0]
    forged = f"{forged_payload}.{original.split('.')[1]}"
    assert verify_install_state(forged, STATE_KEY, NOW_UNIX).result == "signature_mismatch"


def test_expired_state_is_rejected() -> None:
    """A state older than the max age fails."""
    state = issue_install_state(STATE_KEY, "org1", NOW_UNIX)
    assert verify_install_state(state, STATE_KEY, NOW_UNIX + 601).result == "expired"
    assert verify_install_state(state, STATE_KEY, NOW_UNIX + 30, max_age=10).result == "expired"


def test_state_from_the_future_is_rejected() -> None:
    """A state issued well after now fails."""
    state = issue_install_state(STATE_KEY, "org1", NOW_UNIX + 3600)
    assert verify_install_state(state, STATE_KEY, NOW_UNIX).result == "expired"


@pytest.mark.parametrize("state", ["", "nodot", ".sig", "payload."])
def test_malformed_state_is_rejected(state: str) -> None:
    """A state without both parts is malformed."""
    assert verify_install_state(state, STATE_KEY, NOW_UNIX).result == "malformed"


def test_signed_garbage_payload_is_malformed() -> None:
    """A correctly signed payload that is not a state is malformed."""
    for encoded in ("bm90IGpzb24", "e30", "!!!", "a"):
        digest = hmac.new(STATE_KEY.encode(), encoded.encode(), hashlib.sha256).digest()
        signature = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert verify_install_state(f"{encoded}.{signature}", STATE_KEY, NOW_UNIX).result == "malformed"


def test_token_exchange_request_is_form_encoded() -> None:
    """The code exchange posts the authorization_code grant to Linear's token endpoint."""
    request = build_token_exchange_request("code-1", "https://api.watchlamp.dev/cb", "client-1", "shh")
    assert request["url"] == LINEAR_OAUTH_GRANT_URL
    assert request["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert parse_qs(request["body"].decode()) == {
        "grant_type": ["authorization_code"],
        "code": ["code-1"],
        "redirect_uri": ["https://api.watchlamp.dev/cb"],
        "client_id": ["client-1"],
        "client_secret": ["shh"],
    }


def test_token_refresh_request_uses_the_refresh_grant() -> None:
    """A refresh posts the refresh_token grant."""
    request = build_token_refresh_request(ISSUED_REFRESH, "client-1", "shh")
    form = parse_qs(request["body"].decode())
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == [ISSUED_REFRESH]


def test_token_success_reads_tokens_expiry_and_scopes() -> None:
    """A 200 yields the tokens, an absolute expiry and the granted scopes."""
    response = {
        "access_token": ISSUED_ACCESS,
        "token_type": "Bearer",
        "expires_in": 86399,
        "refresh_token": ISSUED_REFRESH,
        "scope": "read write",
    }
    result = parse_token_response(200, body(response), NOW_UNIX)
    assert result.outcome == "success"
    assert result.access_token == ISSUED_ACCESS
    assert result.refresh_token == ISSUED_REFRESH
    assert result.expires_at == NOW_UNIX + 86399
    assert result.scopes == ("read", "write")
    assert ISSUED_ACCESS not in repr(result)


def test_token_success_accepts_a_scope_list_and_no_expiry() -> None:
    """Scopes may come as a list and expiry may be absent."""
    result = parse_token_response(200, body({"access_token": ISSUED_ACCESS, "scope": ["read", "write"]}), NOW_UNIX)
    assert result.scopes == ("read", "write")
    assert result.expires_at is None
    assert result.refresh_token is None


@pytest.mark.parametrize(
    ("status", "payload", "outcome", "error"),
    [
        (400, {"error": "invalid_grant"}, "permanent_failure", "invalid_grant"),
        (400, {"error": "invalid_client"}, "permanent_failure", "invalid_client"),
        (401, {}, "permanent_failure", "invalid_client"),
        (400, {"error": "invalid_request"}, "permanent_failure", "rejected"),
        (429, {}, "retryable_failure", "server_error"),
        (503, {}, "retryable_failure", "server_error"),
    ],
)
def test_token_failures(status: int, payload: object, outcome: str, error: str) -> None:
    """A revoked grant or bad client is permanent; throttling and outages retry."""
    result = parse_token_response(status, body(payload), NOW_UNIX)
    assert result.outcome == outcome
    assert result.error == error
    assert result.access_token is None


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"access_token": ""}'])
def test_malformed_token_success_is_retryable(raw: bytes) -> None:
    """A 200 without a usable access token retries."""
    result = parse_token_response(200, raw, NOW_UNIX)
    assert result.outcome == "retryable_failure"
    assert result.error == "malformed_response"
