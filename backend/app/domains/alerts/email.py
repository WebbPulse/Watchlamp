"""The email sink's subject and plain-text and HTML bodies for trigger and resolve."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from app.domains.alerts.timestamps import rfc3339_utc

if TYPE_CHECKING:
    from app.domains.alerts.models import AlertEvent

EmailAction = Literal["trigger", "resolve"]

_SUBJECT_PREFIX: dict[EmailAction, str] = {"trigger": "Down", "resolve": "Resolved"}
_HEADLINE: dict[EmailAction, str] = {"trigger": "Monitor is down", "resolve": "Monitor has recovered"}


class AlertEmail(BaseModel):
    """A rendered alert email."""

    model_config = ConfigDict(frozen=True)

    subject: str
    text: str
    html: str


def _single_line(value: str) -> str:
    """Collapse line breaks so a value cannot inject extra email headers.

    Args:
        value: User-supplied text.

    Returns:
        The text on one line.
    """
    return " ".join(value.split())


def _email_action(event: AlertEvent) -> EmailAction:
    """Narrow an event's action to the ones email renders.

    Args:
        event: The alert.

    Returns:
        `trigger` or `resolve`.

    Raises:
        ValueError: If the action is `acknowledge`, which email does not send.
    """
    if event.action == "trigger":
        return "trigger"
    if event.action == "resolve":
        return "resolve"
    message = f"email renders trigger and resolve only, not {event.action}"
    raise ValueError(message)


def render_alert_email(event: AlertEvent) -> AlertEmail:
    """Render the subject and bodies for a trigger or resolve alert.

    Args:
        event: The alert to send.

    Returns:
        The subject, plain-text body and HTML body; user text in the HTML is escaped.

    Raises:
        ValueError: If the event is an acknowledge.
    """
    action = _email_action(event)
    summary = _single_line(event.summary)
    subject = f"[Watchlamp] {_SUBJECT_PREFIX[action]}: {summary}"
    occurred_at = rfc3339_utc(event.occurred_at)
    details = [
        ("Severity", event.severity),
        ("Source", event.source),
        ("Monitor", event.monitor_id),
        ("At", occurred_at),
        ("Dedup key", event.dedup_key),
    ]

    text_lines = [_HEADLINE[action], "", event.summary, ""]
    text_lines += [f"{label}: {value}" for label, value in details]
    if event.links:
        text_lines += ["", *(f"{link.text}: {link.href}" for link in event.links)]
    text = "\n".join(text_lines) + "\n"

    rows = "".join(f"<tr><th>{escape(label)}</th><td>{escape(value)}</td></tr>" for label, value in details)
    links = "".join(f'<li><a href="{escape(link.href)}">{escape(link.text)}</a></li>' for link in event.links)
    html = (
        "<!DOCTYPE html><html><body>"
        f"<h1>{escape(_HEADLINE[action])}</h1>"
        f"<p>{escape(event.summary)}</p>"
        f"<table>{rows}</table>" + (f"<ul>{links}</ul>" if links else "") + "</body></html>"
    )
    return AlertEmail(subject=subject, text=text, html=html)
