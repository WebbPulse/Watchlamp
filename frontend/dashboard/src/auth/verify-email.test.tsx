import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ACCOUNT_MESSAGES } from './accountMessages';
import { SIGN_IN_MESSAGES } from './messages';
import { openSignedOut, refusal } from './testing';

afterEach(() => {
  clearPolledQueryCache();
});

const CONFIRM = 'POST /api/auth/verify-email/confirm';
const RESEND = 'POST /api/auth/verify-email';
const LINK = '/verify-email?token=t1';

describe('a verification link', () => {
  it('confirms the address once and leads to sign-in', async () => {
    const network = openSignedOut(LINK, {
      [CONFIRM]: { body: { verified: true, user_id: 'u1' } },
    });

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Email confirmed' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/sign-in'
    );
    expect(
      network.requests
        .filter((r) => r.path.endsWith('/confirm'))
        .map((r) => r.body)
    ).toEqual([{ token: 't1' }]);
  });

  it.each([LINK, '/verify-email'])(
    'offers a new link when %s is dead',
    async (path) => {
      const network = openSignedOut(path, {
        [CONFIRM]: refusal(400, 'INVALID_LINK'),
        [RESEND]: { body: { sent: true } },
      });

      expect(
        await screen.findByRole('heading', {
          name: 'This link no longer works',
        })
      ).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText('Email'), {
        target: { value: 'ada@example.com' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Send a new link' }));
      expect(
        await screen.findByText(ACCOUNT_MESSAGES.linkSent)
      ).toBeInTheDocument();
      expect(
        network.requests.find((r) => r.path === '/api/auth/verify-email')?.body
      ).toEqual({ email: 'ada@example.com' });
    }
  );

  it('says when another link cannot be sent yet', async () => {
    openSignedOut('/verify-email', { [RESEND]: refusal(429, 'RATE_LIMITED') });
    fireEvent.change(await screen.findByLabelText('Email'), {
      target: { value: 'ada@example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send a new link' }));

    expect(
      await screen.findByText(SIGN_IN_MESSAGES.tooManyAttempts)
    ).toBeInTheDocument();
  });

  it('tries the same link again after a failure', async () => {
    const network = openSignedOut(LINK, {
      [CONFIRM]: refusal(500, 'INTERNAL'),
    });
    const retry = await screen.findByRole('button', { name: 'Try again' });
    network.route(CONFIRM, { body: { verified: true, user_id: 'u1' } });
    fireEvent.click(retry);

    expect(
      await screen.findByRole('heading', { name: 'Email confirmed' })
    ).toBeInTheDocument();
  });
});
