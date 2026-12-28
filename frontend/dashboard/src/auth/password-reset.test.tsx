import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ACCOUNT_MESSAGES } from './accountMessages';
import { SIGN_IN_MESSAGES } from './messages';
import { openSignedOut, refusal } from './testing';

afterEach(() => {
  clearPolledQueryCache();
});

const REQUEST = 'POST /api/auth/reset';
const CONFIRM = 'POST /api/auth/reset/confirm';
const LINK = '/reset-password?token=t1';

/**
 * Asks for a reset link.
 *
 * @param email - The address to type.
 */
async function askForLink(email: string): Promise<void> {
  fireEvent.change(await screen.findByLabelText('Email'), {
    target: { value: email },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Send the link' }));
}

/**
 * Types a new password and submits it.
 *
 * @param password - The password to type.
 */
async function setPassword(password = 'correct horse'): Promise<void> {
  fireEvent.change(await screen.findByLabelText('New password'), {
    target: { value: password },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Set password' }));
}

describe('asking for a reset link', () => {
  it('is reached from the sign-in page', async () => {
    openSignedOut('/sign-in', {});
    fireEvent.click(
      await screen.findByRole('link', { name: 'Forgot your password?' })
    );

    expect(
      await screen.findByRole('heading', { name: 'Reset your password' })
    ).toBeInTheDocument();
  });

  it('never says whether the address has an account', async () => {
    const network = openSignedOut('/forgot-password', {
      [REQUEST]: { body: { sent: true, detail: 'Account found.' } },
    });
    await askForLink('nobody@example.com');

    const status = await screen.findByRole('status');
    expect(status).toHaveTextContent(ACCOUNT_MESSAGES.resetRequested);
    expect(status).toHaveTextContent(/^If that address has an account/);
    expect(screen.queryByText(/nobody@example.com|Account found/)).toBeNull();
    expect(
      network.requests.find((r) => r.path === '/api/auth/reset')?.body
    ).toEqual({ email: 'nobody@example.com' });
  });

  it.each([
    [429, SIGN_IN_MESSAGES.tooManyAttempts],
    [503, ACCOUNT_MESSAGES.serverError],
  ])('explains a %i and keeps the form', async (status, message) => {
    openSignedOut('/forgot-password', { [REQUEST]: refusal(status, 'X') });
    await askForLink('ada@example.com');

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByLabelText('Email')).toBeInTheDocument();
  });
});

describe('a reset link', () => {
  it('sets the password and leads to sign-in', async () => {
    const network = openSignedOut(LINK, {
      [CONFIRM]: { body: { reset: true } },
    });
    await setPassword();

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Password changed' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/sign-in'
    );
    expect(
      network.requests.find((r) => r.path === '/api/auth/reset/confirm')?.body
    ).toMatchObject({ token: 't1', new_password: 'correct horse' });
  });

  it.each(['short', 'é'.repeat(40)])(
    'keeps the link when the password %s breaks the rules',
    async (password) => {
      const network = openSignedOut(LINK, {});
      await setPassword(password);

      expect(screen.getByLabelText('New password')).toBeInvalid();
      expect(network.unrouted).toEqual([]);
    }
  );

  it.each([
    [400, 'INVALID_LINK', 'This link no longer works'],
    [422, 'PASSWORD_REJECTED', 'Ask for a new link'],
  ])('leads to a new link after a %i', async (status, code, title) => {
    openSignedOut(LINK, { [CONFIRM]: refusal(status, code) });
    await setPassword();

    expect(
      await screen.findByRole('heading', { name: title })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Get a new link' })
    ).toHaveAttribute('href', '/forgot-password');
  });

  it('says a link without a token is dead', async () => {
    openSignedOut('/reset-password', {});

    expect(
      await screen.findByRole('heading', { name: 'This link no longer works' })
    ).toBeInTheDocument();
  });

  it('keeps the form after a failure that may pass', async () => {
    openSignedOut(LINK, { [CONFIRM]: refusal(500, 'INTERNAL') });
    await setPassword();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      ACCOUNT_MESSAGES.serverError
    );
    expect(screen.getByLabelText('New password')).toBeInTheDocument();
  });
});
