/**
 * What the sign-in page says for each way a sign-in can fail or a session can
 * end.
 */

import { ApiError, ApiNetworkError } from '@webbpulse/api-client';
import { AuthSessionEndedError, getAuthErrorCode } from '@webbpulse/auth';

/** Every sentence the sign-in page can show. */
export const SIGN_IN_MESSAGES = {
  wrongCredentials:
    'That email and password do not match. Check both and try again.',
  tooManyAttempts: 'Too many attempts. Wait a while, then try again.',
  passwordsDisabled: 'Password sign-in is turned off for Watchlamp.',
  unreachable:
    'Watchlamp could not be reached. Check your connection and try again.',
  serverError:
    'Watchlamp had a problem on its side. Your details may be fine; try again in a few minutes.',
  unknown: 'Sign-in failed. Try again.',
  secondFactor:
    'This account needs a second sign-in step, which the dashboard does not support yet.',
  sessionExpired: 'Your session ended. Sign in again to carry on.',
  signedOut: 'You are signed out.',
} as const;

/**
 * Says why a sign-in, or the restore of a session, failed. The API answers an
 * unknown email and a wrong password the same way, and so does the sentence.
 *
 * @param error - What the auth client reported.
 * @returns The sentence to show.
 */
export function describeSignInError(error: Error): string {
  const cause =
    error instanceof AuthSessionEndedError && error.cause instanceof Error
      ? error.cause
      : error;
  if (cause instanceof ApiNetworkError) {
    return SIGN_IN_MESSAGES.unreachable;
  }
  if (!(cause instanceof ApiError)) {
    return SIGN_IN_MESSAGES.unknown;
  }
  if (cause.status === 429) {
    return SIGN_IN_MESSAGES.tooManyAttempts;
  }
  if (getAuthErrorCode(cause) === 'INVALID_CREDENTIALS') {
    return SIGN_IN_MESSAGES.wrongCredentials;
  }
  if (
    cause.status === 403 &&
    errorCodeOf(cause.body) === 'PASSWORDS_DISABLED'
  ) {
    return SIGN_IN_MESSAGES.passwordsDisabled;
  }
  return cause.isServerError
    ? SIGN_IN_MESSAGES.serverError
    : SIGN_IN_MESSAGES.unknown;
}

/**
 * Says why the last session ended.
 *
 * @param ending - The ending the auth client recorded, or null.
 * @returns The sentence to show, or null when no session ended.
 */
export function describeSessionEnding(
  ending: AuthSessionEndedError | null
): string | null {
  if (ending === null) {
    return null;
  }
  return ending.reason === 'logged-out'
    ? SIGN_IN_MESSAGES.signedOut
    : SIGN_IN_MESSAGES.sessionExpired;
}

/**
 * Reads the `error_code` of an API error body.
 *
 * @param body - The untyped body.
 * @returns The code, or undefined when the body carries none.
 */
function errorCodeOf(body: unknown): unknown {
  return typeof body === 'object' && body !== null && 'error_code' in body
    ? body.error_code
    : undefined;
}
