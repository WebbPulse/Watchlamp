"""The public page a confirmation link opens.

The link carries its token in the URL fragment, which a browser never sends, so no gateway,
CDN or proxy log can record it. The page's script takes the token out of the address bar,
shows the address it names, and posts it in a request body when the reader presses the button.
The page loads nothing but itself: its one inline script is allowed by hash alone.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Final

SCRIPT: Final = """
(() => {
  const heading = document.querySelector('h1');
  const message = document.querySelector('p');
  const button = document.querySelector('button');
  let token = '';

  const show = (title, text) => {
    document.title = title;
    heading.textContent = title;
    message.textContent = text;
    button.hidden = true;
  };

  const invalid = () => show(
    'This link is not valid',
    'It may have expired or already been used. If you still need alerts, '
      + 'ask the person who set them up to save the alert again for a new link.',
  );

  const addressIn = (value) => {
    try {
      const subject = value.split('.')[0].replaceAll('-', '+').replaceAll('_', '/');
      const bytes = Uint8Array.from(atob(subject), (character) => character.charCodeAt(0));
      return new TextDecoder().decode(bytes).split('\\n')[1] || '';
    } catch {
      return '';
    }
  };

  const open = () => {
    token = location.hash.slice(1);
    history.replaceState(null, '', location.pathname);
    const address = addressIn(token);
    if (!address) {
      invalid();
      return;
    }
    show('Confirm Watchlamp alert email', `Send Watchlamp alert email to ${address}?`);
    button.disabled = false;
    button.hidden = false;
  };

  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const response = await fetch(location.pathname, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      });
      if (response.ok) {
        const { address } = await response.json();
        show('Confirmed', `${address} will now receive Watchlamp alert email.`);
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
"""

_SCRIPT_HASH: Final = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()

PAGE: Final = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Confirm Watchlamp alert email</title></head>"
    "<body><main><h1>Confirm Watchlamp alert email</h1>"
    '<p role="status">This page needs JavaScript to confirm your address.</p>'
    '<button type="button" hidden>Confirm</button></main>'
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
