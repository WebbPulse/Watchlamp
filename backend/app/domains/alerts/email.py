"""The email sink's subject and plain-text and HTML bodies for trigger and resolve."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from app.domains.alerts.timestamps import rfc3339_utc

if TYPE_CHECKING:
    from app.domains.alerts.models import AlertEvent

EmailAction = Literal["trigger", "resolve"]

_SUBJECT_PREFIX: dict[EmailAction, str] = {"trigger": "Down", "resolve": "Resolved"}
_HEADLINE: dict[EmailAction, str] = {"trigger": "Monitor is down", "resolve": "Monitor has recovered"}
_TEST_LABEL = "Test alert"


@dataclass(frozen=True, slots=True)
class EmailFooter:
    """The links every alert email ends with.

    Attributes:
        unsubscribe_url: The page that unsubscribes this recipient from the org's alert email.
        privacy_url: The privacy policy.
        terms_url: The terms of service.
    """

    unsubscribe_url: str
    privacy_url: str
    terms_url: str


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


def _footer_bodies(footer: EmailFooter) -> tuple[str, str]:
    """Render the footer for each body.

    Args:
        footer: The footer's links.

    Returns:
        The plain-text footer and the HTML footer.
    """
    links = [
        ("Unsubscribe from this organization's alerts", footer.unsubscribe_url),
        ("Privacy", footer.privacy_url),
        ("Terms", footer.terms_url),
    ]
    text = "\n".join(f"{label}: {url}" for label, url in links)
    anchors = " | ".join(f'<a href="{escape(url)}">{escape(label)}</a>' for label, url in links)
    return text, f"<hr><p>{anchors}</p>"


def render_alert_email(event: AlertEvent, footer: EmailFooter) -> AlertEmail:
    """Render the subject and bodies for a trigger or resolve alert.

    Args:
        event: The alert to send.
        footer: The links both bodies end with.

    Returns:
        The subject, plain-text body and HTML body; user text in the HTML is escaped.

    Raises:
        ValueError: If the event is an acknowledge.
    """
    action = _email_action(event)
    summary = _single_line(event.summary)
    headline = _TEST_LABEL if event.is_test else _HEADLINE[action]
    subject = f"[Watchlamp] {summary}" if event.is_test else f"[Watchlamp] {_SUBJECT_PREFIX[action]}: {summary}"
    occurred_at = rfc3339_utc(event.occurred_at)
    details = [
        ("Severity", event.severity),
        ("Source", event.source),
        ("Monitor", event.monitor_id),
        ("At", occurred_at),
        ("Dedup key", event.dedup_key),
    ]

    text_lines = [headline, "", event.summary, ""]
    text_lines += [f"{label}: {value}" for label, value in details]
    if event.links:
        text_lines += ["", *(f"{link.text}: {link.href}" for link in event.links)]
    footer_text, footer_html = _footer_bodies(footer)
    text = "\n".join([*text_lines, "", "--", footer_text]) + "\n"

    rows = "".join(f"<tr><th>{escape(label)}</th><td>{escape(value)}</td></tr>" for label, value in details)
    links = "".join(f'<li><a href="{escape(link.href)}">{escape(link.text)}</a></li>' for link in event.links)
    html = (
        "<!DOCTYPE html><html><body>"
        f"<h1>{escape(headline)}</h1>"
        f"<p>{escape(event.summary)}</p>"
        f"<table>{rows}</table>" + (f"<ul>{links}</ul>" if links else "") + f"{footer_html}</body></html>"
    )
    return AlertEmail(subject=subject, text=text, html=html)
