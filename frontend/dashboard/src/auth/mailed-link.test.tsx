import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import indexHtml from '../../index.html?raw';
import { openInBrowser, refusal } from './testing';

afterEach(() => {
  clearPolledQueryCache();
  window.history.replaceState(null, '', '/');
});

const VERIFY = 'POST /api/auth/verify-email/confirm';
const RESET = 'POST /api/auth/reset/confirm';

/**
 * Reads the address the window shows.
 *
 * @returns The path and query.
 */
function shownAddress(): string {
  return `${window.location.pathname}${window.location.search}`;
}

describe('the token of a mailed link', () => {
  it('leaves the address of a verification link, which still confirms', async () => {
    const network = openInBrowser('/verify-email?token=t1&from=mail', {
      [VERIFY]: { body: { verified: true, user_id: 'u1' } },
    });
    const entries = window.history.length;

    expect(
      await screen.findByRole('heading', { name: 'Email confirmed' })
    ).toBeInTheDocument();
    expect(shownAddress()).toBe('/verify-email?from=mail');
    expect(window.history.length).toBe(entries);
    expect(
      network.requests
        .filter((r) => r.path.endsWith('/confirm'))
        .map((r) => r.body)
    ).toEqual([{ token: 't1' }]);
  });

  it('is still held when a verification is tried again', async () => {
    const network = openInBrowser('/verify-email?token=t1', {
      [VERIFY]: refusal(500, 'INTERNAL'),
    });
    const retry = await screen.findByRole('button', { name: 'Try again' });
    expect(shownAddress()).toBe('/verify-email');
    network.route(VERIFY, { body: { verified: true, user_id: 'u1' } });
    fireEvent.click(retry);

    expect(
      await screen.findByRole('heading', { name: 'Email confirmed' })
    ).toBeInTheDocument();
    expect(
      network.requests
        .filter((r) => r.path.endsWith('/confirm'))
        .map((r) => r.body)
    ).toEqual([{ token: 't1' }, { token: 't1' }]);
  });

  it('leaves the address of a reset link, which still sets the password', async () => {
    const network = openInBrowser('/reset-password?token=t1', {
      [RESET]: { body: { reset: true } },
    });
    const password = await screen.findByLabelText('New password');
    await waitFor(() => {
      expect(shownAddress()).toBe('/reset-password');
    });
    fireEvent.change(password, { target: { value: 'correct horse' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set password' }));

    expect(
      await screen.findByRole('heading', { name: 'Password changed' })
    ).toBeInTheDocument();
    expect(
      network.requests.find((r) => r.path === '/api/auth/reset/confirm')?.body
    ).toMatchObject({ token: 't1', new_password: 'correct horse' });
  });
});

describe('the document', () => {
  it('turns the referrer off before it loads anything', () => {
    const page = new DOMParser().parseFromString(indexHtml, 'text/html');
    const policy = page.querySelector('meta[name="referrer"]');
    const firstLoad = page.querySelector('link, script');

    expect(policy?.getAttribute('content')).toBe('no-referrer');
    expect(firstLoad).not.toBeNull();
    expect(
      firstLoad === null ? 0 : policy?.compareDocumentPosition(firstLoad)
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});
