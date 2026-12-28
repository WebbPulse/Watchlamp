"""The public page an unsubscribe link opens.

Opening it changes nothing, so a scanner that fetches links unsubscribes nobody. The page's
script takes the token from the fragment, or from the query string when the reader opened
the one-click link by hand, clears it from the address bar, and posts it in a request body
when the reader presses the button. Once unsubscribed it offers the way back: an undo while
the server allows one, else a link by email, which opens this same page. The page loads
nothing but itself: its one inline script is allowed by hash alone.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Final

from app.domains.alerts.unsubscribe_links import RESUBSCRIBE_PREFIX
from app.unsubscribe_redaction import TOKEN_PARAMETER, UNSUBSCRIBE_PATH

SCRIPT: Final = (
    """
(() => {
  const heading = document.querySelector('h1');
  const message = document.querySelector('p');
  const button = document.querySelector('button');
  let token = '';
  let action = '';

  const show = (title, text) => {
    document.title = title;
    heading.textContent = title;
    message.textContent = text;
    button.hidden = true;
  };

  const offer = (label, nextAction) => {
    action = nextAction;
    button.textContent = label;
    button.disabled = false;
    button.hidden = false;
  };

  const invalid = () => show(
    'This link is not valid',
    action === 'resubscribe'
      ? 'It may have expired or been used. Open the unsubscribe link in an alert email to ask for a new one.'
      : 'The alert may have been removed, or may no longer email you. '
        + 'If alert email keeps arriving, use the link in the latest one.',
  );

  const open = () => {
    token = location.hash.slice(1) || new URLSearchParams(location.search).get('TOKEN_PARAMETER') || '';
    action = '';
    history.replaceState(null, '', location.pathname);
    if (!token) {
      invalid();
    } else if (token.startsWith('RESUBSCRIBE_PREFIX')) {
      show('Get Watchlamp alerts again', 'Start sending this organization\u2019s alerts to your email address again?');
      offer('Get alerts again', 'resubscribe');
    } else {
      show('Unsubscribe from Watchlamp alerts', 'Stop sending this organization\u2019s alerts to your email address?');
      offer('Unsubscribe', 'unsubscribe');
    }
  };

  const done = (answer) => {
    if (action === 'resubscribe') {
      show('You are no longer unsubscribed', 'This organization can send alerts to your email address again.');
    } else if (action === 'email_link') {
      show('Check your email', 'If we can email you, a link to get alerts again is on its way. It works for one hour.');
    } else if (answer.resubscribe_token) {
      token = answer.resubscribe_token;
      show('Unsubscribed', 'This organization\u2019s alerts will no longer be sent to your email address.');
      offer('Undo', 'resubscribe');
    } else {
      show(
        'Unsubscribed',
        'This organization\u2019s alerts will no longer be sent to your email address. '
          + 'To get them again, ask for a link by email.',
      );
      offer('Email me a link', 'email_link');
    }
  };

  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const response = await fetch('UNSUBSCRIBE_PATH', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token, action }),
      });
      if (response.ok) {
        done(await response.json());
      } else if (response.status === 400 || response.status === 422) {
        invalid();
      } else {
        throw new Error('unavailable');
      }
    } catch {
      message.textContent = 'Something went wrong. Try again in a moment.';
      button.disabled = false;
    }
  });

  addEventListener('hashchange', () => {
    if (location.hash) {
      open();
    }
  });
  open();
})();
""".replace("TOKEN_PARAMETER", TOKEN_PARAMETER)
    .replace("UNSUBSCRIBE_PATH", UNSUBSCRIBE_PATH)
    .replace("RESUBSCRIBE_PREFIX", RESUBSCRIBE_PREFIX)
)

_SCRIPT_HASH: Final = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()

PAGE: Final = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Unsubscribe from Watchlamp alerts</title></head>"
    "<body><main><h1>Unsubscribe from Watchlamp alerts</h1>"
    '<p role="status">This page needs JavaScript to unsubscribe you.</p>'
    '<button type="button" hidden>Unsubscribe</button></main>'
    f"<script>{SCRIPT}</script></body></html>"
)

PAGE_HEADERS: Final[dict[str, str]] = {
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}
