/** How a check's fields read on screen. */

import { formatDateTime } from '@webbpulse/app-shell/time';

import type { CheckErrorKind, CheckResult } from './schemas';

/** The words each failure reason is read as. */
const ERROR_WORDS: Readonly<Record<CheckErrorKind, string>> = {
  timeout: 'No answer before the timeout',
  dns: 'The host name did not resolve',
  connect: 'The connection failed',
  tls: 'The TLS handshake failed',
  ssrf_blocked: 'The target is a private address, which is not checked',
  assertion_failed: 'The body did not match the assertion',
  status_mismatch: 'Unexpected status code',
  too_large: 'The response was too large to read',
};

/**
 * Says why a check failed.
 *
 * @param check - The check.
 * @returns The reason, or null when it did not fail.
 */
export function describeFailure(
  check: Pick<CheckResult, 'error_kind'>
): string | null {
  return check.error_kind === null ? null : ERROR_WORDS[check.error_kind];
}

/**
 * Writes when a check ran, to the second, because checks run as often as
 * every 30 seconds.
 *
 * @param check - The check.
 * @returns The local date and time.
 */
export function formatCheckedAt(
  check: Pick<CheckResult, 'checked_at'>
): string {
  return formatDateTime(check.checked_at, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
  });
}

/**
 * Identifies a check within its monitor. Two regions may check at the same
 * moment, and a region may both check and confirm.
 *
 * @param check - The check.
 * @returns The key.
 */
export function checkKey(
  check: Pick<CheckResult, 'checked_at' | 'region' | 'role'>
): string {
  return `${check.checked_at} ${check.region} ${check.role}`;
}
