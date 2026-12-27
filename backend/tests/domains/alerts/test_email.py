"""The alert email's subject and bodies."""

from __future__ import annotations

from typing import Literal

import pytest

from app.domains.alerts.email import EmailFooter, render_alert_email
from app.domains.alerts.models import AlertLink
from tests.domains.alerts.conftest import make_event
from tests.domains.alerts.fakes import FOOTER


def test_trigger_email() -> None:
    """A trigger renders a Down subject and both bodies carry the details."""
    email = render_alert_email(make_event("trigger"), FOOTER)
    assert email.subject == "[Watchlamp] Down: api.example.com is down"
    assert email.text.startswith("Monitor is down\n\napi.example.com is down\n")
    assert "Severity: critical" in email.text
    assert "At: 2026-12-09T07:04:24.546Z" in email.text
    assert "Incident: https://app.watchlamp.dev/incidents/inc1" in email.text
    assert "<h1>Monitor is down</h1>" in email.html
    assert '<a href="https://app.watchlamp.dev/incidents/inc1">Incident</a>' in email.html


def test_resolve_email() -> None:
    """A resolve renders a Resolved subject and recovery headline."""
    email = render_alert_email(make_event("resolve"), FOOTER)
    assert email.subject == "[Watchlamp] Resolved: api.example.com is down"
    assert email.text.startswith("Monitor has recovered\n")
    assert "<h1>Monitor has recovered</h1>" in email.html


def test_email_without_links_omits_the_list() -> None:
    """No links means no empty list in the HTML."""
    event = make_event().model_copy(update={"links": ()})
    assert "<ul>" not in render_alert_email(event, FOOTER).html


def test_acknowledge_is_not_emailed() -> None:
    """Email renders trigger and resolve only."""
    with pytest.raises(ValueError, match="acknowledge"):
        render_alert_email(make_event("acknowledge"), FOOTER)


def test_html_escapes_user_supplied_text() -> None:
    """Summary, source, link text and href are escaped in the HTML body."""
    event = make_event(summary='<script>alert("x")</script> & down').model_copy(
        update={
            "source": "<b>src</b>",
            "links": (AlertLink(href='https://x.test/?a=1&b="2"', text="<img src=x onerror=1>"),),
        }
    )
    html = render_alert_email(event, FOOTER).html
    assert "<script>" not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; down" in html
    assert "&lt;b&gt;src&lt;/b&gt;" in html
    assert "&lt;img src=x onerror=1&gt;" in html
    assert 'href="https://x.test/?a=1&amp;b=&quot;2&quot;"' in html


def test_plain_text_keeps_user_text_verbatim() -> None:
    """The plain-text body is not HTML-escaped."""
    email = render_alert_email(make_event(summary="a < b & c"), FOOTER)
    assert "a < b & c" in email.text


def test_subject_strips_line_breaks() -> None:
    """A multi-line summary cannot inject headers through the subject."""
    email = render_alert_email(make_event(summary="down\r\nBcc: victim@example.com"), FOOTER)
    assert "\r" not in email.subject
    assert "\n" not in email.subject
    assert email.subject == "[Watchlamp] Down: down Bcc: victim@example.com"


@pytest.mark.parametrize("action", ["trigger", "resolve"])
def test_both_bodies_end_with_the_footer_links(action: Literal["trigger", "resolve"]) -> None:
    """Every alert email links to unsubscribing, the privacy policy and the terms."""
    email = render_alert_email(make_event(action), FOOTER)

    for url in (FOOTER.unsubscribe_url, FOOTER.privacy_url, FOOTER.terms_url):
        assert url in email.text
        assert f'<a href="{url}">' in email.html
    assert email.html.endswith("</p></body></html>")


def test_footer_links_are_escaped() -> None:
    """A footer URL cannot break out of its attribute."""
    footer = EmailFooter(unsubscribe_url='https://x.test/"><b>', privacy_url="https://p", terms_url="https://t")

    assert '"><b>' not in render_alert_email(make_event(), footer).html
