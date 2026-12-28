import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import {
  addRecipient,
  describeRecipient,
  explainFailedResend,
  MAX_RECIPIENTS,
} from './recipients';

/**
 * The API's refusal to resend a confirmation.
 *
 * @param code - The error code.
 * @param retryAfterSeconds - When it may be tried again.
 * @returns The error.
 */
function refusal(code: string, retryAfterSeconds?: number): ApiError {
  return new ApiError({
    status: 429,
    statusText: code,
    method: 'POST',
    url: 'https://api.example.test/resend',
    retryAfterSeconds,
    body: {
      success: false,
      status: 429,
      error_code: code,
      message: 'Not now.',
      request_id: 'test',
    },
  });
}

describe('addRecipient', () => {
  it('adds a trimmed address', () => {
    expect(addRecipient(['a@example.com'], ' b@example.com ')).toEqual({
      recipients: ['a@example.com', 'b@example.com'],
      problem: null,
    });
  });

  it.each([
    '',
    'oncall',
    'oncall@localhost',
    'a@example.com, b@example.com',
    'On Call <oncall@example.com>',
    `${'a'.repeat(65)}@example.com`,
  ])('refuses %j', (typed) => {
    expect(addRecipient([], typed).problem).toMatch(/Enter one email address/);
  });

  it('refuses an address already on the list in another case', () => {
    expect(
      addRecipient(['oncall@example.com'], 'OnCall@Example.com').problem
    ).toMatch(/already a recipient/);
  });

  it('refuses one address too many', () => {
    const full = Array.from(
      { length: MAX_RECIPIENTS },
      (_, index) => `r${String(index)}@example.com`
    );
    expect(addRecipient(full, 'more@example.com').problem).toMatch(
      /20 recipients at most/
    );
  });
});

describe('describeRecipient', () => {
  it.each([
    [{ status: 'confirmed' }, 'Confirmed', false],
    [{ status: 'pending' }, 'Pending', true],
    [{ status: 'pending', unconfirmed_reason: 'bounce' }, 'Bounced', true],
    [
      { status: 'pending', unconfirmed_reason: 'complaint' },
      'Reported as spam',
      false,
    ],
    [{ status: 'unsubscribed' }, 'Unsubscribed', false],
  ] as const)('%j reads as %s', (state, label, canResend) => {
    expect(
      describeRecipient({ address: 'a@example.com', ...state })
    ).toMatchObject({ label, canResend });
  });
});

describe('explainFailedResend', () => {
  it('says when the cooldown ends', () => {
    expect(explainFailedResend(refusal('RESEND_COOLDOWN', 61))).toBe(
      'Not now. Try again in 2 minutes.'
    );
  });

  it('keeps the message alone when no time is given', () => {
    expect(explainFailedResend(refusal('RESEND_COOLDOWN'))).toBe('Not now.');
    expect(explainFailedResend(refusal('EMAIL_CAP_REACHED', 60))).toBe(
      'Not now.'
    );
  });
});
