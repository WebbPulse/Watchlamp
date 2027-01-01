/**
 * The arithmetic and wording of a monitor's daily uptime. A day without
 * checks is a gap, never a perfect day.
 */

import { formatDateTime } from '@webbpulse/app-shell/time';

import type { DailyUptime } from '../checks/schemas';
import { formatMs } from '../config';

/** What stands in for a figure when no check ran. */
export const NO_DATA = 'No data';

/** A span of days the uptime card gives one figure for. */
export interface UptimeWindow {
  /** What the span is called. */
  readonly label: string;
  /** How many days it covers, today included. */
  readonly days: number;
}

/** The spans shown. The API counts by UTC day, so the shortest is today. */
export const UPTIME_WINDOWS: readonly UptimeWindow[] = [
  { label: 'Today', days: 1 },
  { label: '7 days', days: 7 },
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
];

/** The checks of a span of days, added up. */
export interface UptimeTotals {
  /** How many checks ran. */
  readonly checks: number;
  /** How many of them failed. */
  readonly failures: number;
  /** The percentage that passed, or null when none ran. */
  readonly uptime: number | null;
}

/**
 * Adds up the last days. The percentage is taken over all their checks, not
 * averaged by day, and is cut to two decimals so one failure never reads as
 * 100%.
 *
 * @param days - Every day, oldest first.
 * @param count - How many of the last days to add up.
 * @returns The totals.
 */
export function totalsOver(
  days: readonly DailyUptime[],
  count: number
): UptimeTotals {
  const span = days.slice(-count);
  const checks = span.reduce((sum, day) => sum + day.checks, 0);
  const failures = span.reduce((sum, day) => sum + day.failures, 0);
  return {
    checks,
    failures,
    uptime:
      checks === 0
        ? null
        : Math.floor(((checks - failures) * 10_000) / checks) / 100,
  };
}

/**
 * Writes an uptime percentage.
 *
 * @param uptime - The percentage, or null when no check ran.
 * @returns Such as `99.98%`, or `No data`.
 */
export function formatUptime(uptime: number | null): string {
  return uptime === null ? NO_DATA : `${String(uptime)}%`;
}

/**
 * Says how many checks failed.
 *
 * @param totals - The checks run and failed.
 * @returns Such as `3 of 2,880 checks failed`.
 */
export function describeFailures({
  checks,
  failures,
}: Pick<UptimeTotals, 'checks' | 'failures'>): string {
  if (checks === 0) {
    return 'No checks ran';
  }
  const noun = checks === 1 ? 'check' : 'checks';
  return `${failures.toLocaleString()} of ${checks.toLocaleString()} ${noun} failed`;
}

/**
 * Names a day by its UTC date, marking today as still running.
 *
 * @param day - The day.
 * @returns Such as `Dec 26`, or `Dec 27, so far`.
 */
export function formatDay(day: Pick<DailyUptime, 'day' | 'partial'>): string {
  const date = formatDateTime(`${day.day}T00:00:00Z`, {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
  return day.partial ? `${date}, so far` : date;
}

/**
 * Writes a day's response time.
 *
 * @param ms - The milliseconds, or null without a sample.
 * @returns The time, or `No data`.
 */
export function formatResponse(ms: number | null): string {
  return ms === null ? NO_DATA : formatMs(ms);
}
