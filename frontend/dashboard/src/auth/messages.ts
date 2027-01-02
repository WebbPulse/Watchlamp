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
  accountUnknown:
    'Sign-in could not be completed because Watchlamp could not tell which account it was for. Try again, and contact support if it keeps happening.',
  sessionExpired: 'Your session ended. Sign in again to carry on.',
  signedOut: 'You are signed out.',
} as const;

/**
 * Says how long to wait after too many attempts, rounded up so a try at the
 * time named is not refused again.
 *
 * @param retryAfterSeconds - The wait the API asked for, if it named one.
 * @returns The sentence, without a time when the API named no usable wait.
 */
function describeTooManyAttempts(
  retryAfterSeconds: number | undefined
): string {
  if (
    retryAfterSeconds === undefined ||
    !Number.isFinite(retryAfterSeconds) ||
    retryAfterSeconds <= 0
  ) {
    return SIGN_IN_MESSAGES.tooManyAttempts;
  }
  const seconds = Math.ceil(retryAfterSeconds);
  const wait =
    seconds < 60
      ? countOf(seconds, 'second')
      : countOf(Math.ceil(seconds / 60), 'minute');
  return `Too many attempts. Try again in ${wait}.`;
}

/**
 * Words a count of a unit of time.
 *
 * @param count - How many.
 * @param unit - The unit in the singular.
 * @returns The count with its unit, such as `1 minute` or `15 minutes`.
 */
function countOf(count: number, unit: 'second' | 'minute'): string {
  return `${String(count)} ${unit}${count === 1 ? '' : 's'}`;
}

/**
 * Says why a sign-in, or the restore of a session, failed. The API answers an
 * unknown email and a wrong password the same way, and so does the sentence.
 *
 * @param error - What the auth client reported.
 * @returns The sentence to show.
 */
export function describeSignInError(error: Error): string {
  if (
    error instanceof AuthSessionEndedError &&
    error.reason === 'account-unknown'
  ) {
    return SIGN_IN_MESSAGES.accountUnknown;
  }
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
    return describeTooManyAttempts(cause.retryAfterSeconds);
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
