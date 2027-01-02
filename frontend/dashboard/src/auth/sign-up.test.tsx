import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ACCOUNT_MESSAGES } from './accountMessages';
import { SIGN_IN_MESSAGES } from './messages';
import { openSignedOut, refusal } from './testing';

afterEach(() => {
  clearPolledQueryCache();
});

const REGISTER = 'POST /api/auth/register';
const RESEND = 'POST /api/auth/verify-email';

/**
 * Fills the sign-up form in and submits it.
 *
 * @param password - The password to type.
 */
async function signUp(password = 'correct horse'): Promise<void> {
  fireEvent.change(await screen.findByLabelText('Email'), {
    target: { value: ' ada@example.com ' },
  });
  fireEvent.change(screen.getByLabelText('Password'), {
    target: { value: password },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Sign up' }));
}

describe('signing up', () => {
  it('registers and asks the visitor to check their email', async () => {
    const network = openSignedOut('/sign-up', {
      [REGISTER]: refusal(403, 'EMAIL_VERIFICATION_REQUIRED'),
    });
    await signUp();

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Check your email' })
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('ada@example.com');
    expect(
      network.requests.find((r) => r.path === '/api/auth/register')?.body
    ).toEqual({ email: 'ada@example.com', password: 'correct horse' });
  });

  it.each(['short', 'é'.repeat(40)])(
    'refuses the password %s without sending it',
    async (password) => {
      const network = openSignedOut('/sign-up', {});
      await signUp(password);

      expect(screen.getByLabelText('Password')).toBeInvalid();
      expect(network.unrouted).toEqual([]);
    }
  );

  it('says sign-up is not open while registration is closed', async () => {
    openSignedOut('/sign-up', {
      [REGISTER]: refusal(403, 'REGISTRATION_DISABLED'),
    });
    await signUp();

    expect(
      await screen.findByRole('heading', { name: 'Sign-up is not open yet' })
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'No account was created'
    );
    expect(screen.queryByLabelText('Email')).not.toBeInTheDocument();
  });

  it('offers another link when the first could not be sent', async () => {
    const network = openSignedOut('/sign-up', {
      [REGISTER]: refusal(503, 'EMAIL_UNAVAILABLE'),
      [RESEND]: { body: { sent: true } },
    });
    await signUp();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      ACCOUNT_MESSAGES.emailUnavailable
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send a new link' }));
    expect(
      await screen.findByText(ACCOUNT_MESSAGES.linkSent)
    ).toBeInTheDocument();
    expect(
      network.requests.find((r) => r.path === '/api/auth/verify-email')?.body
    ).toEqual({ email: 'ada@example.com' });
    expect(
      screen.getByRole('button', { name: /Send again in/ })
    ).toBeDisabled();
  });

  it.each([
    [422, 'PASSWORD_REJECTED', ACCOUNT_MESSAGES.passwordRefused],
    [429, 'RATE_LIMITED', SIGN_IN_MESSAGES.tooManyAttempts],
    [500, 'INTERNAL', ACCOUNT_MESSAGES.serverError],
    [400, 'EMAIL_REQUIRED', ACCOUNT_MESSAGES.unknown],
  ])('keeps the form and explains a %i', async (status, code, message) => {
    openSignedOut('/sign-up', { [REGISTER]: refusal(status, code) });
    await signUp();

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByLabelText('Email')).toHaveDisplayValue(
      /ada@example.com/
    );
  });
});
