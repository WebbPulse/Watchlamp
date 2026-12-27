/**
 * How a monitor's fields read on screen. Every value comes from the monitor
 * the API returned; what the API does not report is said to be unreported,
 * never guessed.
 */

import { formatCount } from '@webbpulse/api-client';

import type { Monitor } from '../api/schemas';

/** The five states the dashboard draws a monitor in. */
export type DisplayState = 'up' | 'down' | 'degraded' | 'paused' | 'unknown';

/** The words each display state is read as. */
export const STATE_LABELS: Readonly<Record<DisplayState, string>> = {
  up: 'Up',
  down: 'Down',
  degraded: 'Degraded',
  paused: 'Paused',
  unknown: 'Unknown',
};

/**
 * Maps a monitor to the state it is drawn in. A paused monitor reads as
 * paused whatever its last state, and a monitor still waiting on its first
 * check reads as unknown.
 *
 * @param monitor - The monitor.
 * @returns Its display state.
 */
export function displayState(
  monitor: Pick<Monitor, 'paused' | 'state'>
): DisplayState {
  if (monitor.paused || monitor.state === 'paused') {
    return 'paused';
  }
  if (monitor.state === 'pending') {
    return 'unknown';
  }
  return monitor.state;
}

/**
 * Whether the monitor has been checked at least once.
 *
 * @param monitor - The monitor.
 * @returns False while it waits on its first check.
 */
export function hasBeenChecked(monitor: Pick<Monitor, 'state'>): boolean {
  return monitor.state !== 'pending';
}

/**
 * The time of the monitor's last check, when the API reports one. The API
 * adds `last_checked_at` with UPTM-104; until then this is always null.
 *
 * @param monitor - The monitor.
 * @returns The ISO timestamp, or null when none is reported.
 */
export function lastCheckedAt(
  monitor: Pick<Monitor, 'last_checked_at'>
): string | null {
  return monitor.last_checked_at ?? null;
}

/**
 * Whether any of the monitors carries a last-check time, so the column is
 * drawn only once the API reports it.
 *
 * @param monitors - The monitors shown.
 * @returns True when at least one has a last-check time.
 */
export function reportsLastCheck(
  monitors: readonly Pick<Monitor, 'last_checked_at'>[]
): boolean {
  return monitors.some((monitor) => lastCheckedAt(monitor) !== null);
}

/**
 * Formats a check interval as the dashboard writes it, such as `30s` or `5m`.
 *
 * @param seconds - The interval in seconds.
 * @returns The short interval.
 */
export function formatInterval(seconds: number): string {
  if (seconds < 60 || seconds % 60 !== 0) {
    return `${String(seconds)}s`;
  }
  return `${String(seconds / 60)}m`;
}

/**
 * Formats a check interval as a sentence fragment for assistive technology.
 *
 * @param seconds - The interval in seconds.
 * @returns Such as `every 30 seconds` or `every 5 minutes`.
 */
export function describeInterval(seconds: number): string {
  if (seconds < 60 || seconds % 60 !== 0) {
    return `every ${String(seconds)} seconds`;
  }
  const minutes = seconds / 60;
  return minutes === 1 ? 'every minute' : `every ${String(minutes)} minutes`;
}

/** What the API said about the size of the whole list. */
export interface ListTotal {
  readonly total: number;
  readonly isLowerBound: boolean;
}

/**
 * Words the size of the list. With a total from the API it is the total;
 * without one it is only how many are shown, never called a total.
 *
 * @param loaded - How many monitors are loaded.
 * @param hasMore - Whether more pages remain.
 * @param total - The total the API reported, if it reported one.
 * @returns The count line.
 */
export function describeCount(
  loaded: number,
  hasMore: boolean,
  total: ListTotal | null
): string {
  const count = formatCount({
    total: total?.total ?? null,
    totalIsLowerBound: total?.isLowerBound ?? false,
    loadedCount: loaded,
    hasMore,
  });
  if (total !== null) {
    return `${count} ${total.total === 1 && !total.isLowerBound ? 'monitor' : 'monitors'}`;
  }
  return hasMore ? `${String(loaded)} shown, more to load` : `${count} shown`;
}
