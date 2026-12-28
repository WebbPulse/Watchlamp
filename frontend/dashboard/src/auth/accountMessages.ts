/** What the sign-up, email link and password reset pages say when a request is refused. */

import { ApiError, ApiNetworkError } from '@webbpulse/api-client';
import type { EmailRequestRefused } from '@webbpulse/auth';

import { describeTooManyAttempts, SIGN_IN_MESSAGES } from './messages';

/** The sentences of the account pages. */
export const ACCOUNT_MESSAGES = {
  emailUnavailable:
    'Watchlamp could not send email just now. Try again in a few minutes.',
  passwordRefused: 'That password was not accepted. Choose a different one.',
  serverError:
    'Watchlamp had a problem on its side. Try again in a few minutes.',
  unknown: 'That did not work. Try again.',
  linkSent: 'If that address still needs confirming, a new link is on its way.',
  resetRequested:
    'If that address has an account, a link to set a new password is on its way. It works for one hour.',
} as const;

/**
 * Says why an account request failed, for a failure no page handles itself.
 *
 * @param error - What the auth client threw.
 * @returns The sentence to show.
 */
export function describeAccountError(error: unknown): string {
  if (error instanceof ApiNetworkError) {
    return SIGN_IN_MESSAGES.unreachable;
  }
  if (!(error instanceof ApiError)) {
    return ACCOUNT_MESSAGES.unknown;
  }
  if (error.status === 429) {
    return describeTooManyAttempts(error.retryAfterSeconds);
  }
  return error.isServerError
    ? ACCOUNT_MESSAGES.serverError
    : ACCOUNT_MESSAGES.unknown;
}

/**
 * Says why a request for an emailed link was refused.
 *
 * @param refusal - The refusal the auth client resolved to.
 * @returns The sentence to show.
 */
export function describeEmailRefusal(refusal: EmailRequestRefused): string {
  return refusal.reason === 'rate-limited'
    ? describeTooManyAttempts(refusal.retryAfter)
    : ACCOUNT_MESSAGES.emailUnavailable;
}
