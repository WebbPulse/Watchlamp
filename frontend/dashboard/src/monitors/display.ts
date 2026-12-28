/**
 * How a monitor's fields read on screen. Every value comes from the monitor
 * the API returned; what the API does not report is said to be unreported,
 * never guessed.
 */

import { formatCount } from '@webbpulse/api-client';

import type { ListTotal } from '../api/listTotal';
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

/** What stands in for the state of a monitor waiting on its first check. */
export const NOT_CHECKED_YET = 'Not checked yet';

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
 * Whether the monitor may have been checked at least once. Resuming a paused
 * monitor puts it back to `pending` and keeps its last check time, so only a
 * pending monitor with no such time is known to be unchecked.
 *
 * @param monitor - The monitor.
 * @returns False only while it waits on its first check.
 */
export function hasBeenChecked(
  monitor: Pick<Monitor, 'state' | 'last_checked_at'>
): boolean {
  return monitor.state !== 'pending' || lastCheckedAt(monitor) !== null;
}

/**
 * The time of the monitor's last check. It is null before the first check, and
 * for a monitor last checked before the API kept the time.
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
 * How long the target took to answer the monitor's last check.
 *
 * @param monitor - The monitor.
 * @returns The milliseconds, or null when none is reported.
 */
export function lastResponseMs(
  monitor: Pick<Monitor, 'last_response_ms'>
): number | null {
  return monitor.last_response_ms ?? null;
}

/**
 * Whether any of the monitors carries a last-check time, so a list without
 * one does not repeat that it is missing on every card.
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

/**
 * Shortens a monitor's target for a card by dropping `https://`. Any other
 * scheme stays, so an unencrypted target still shows as one.
 *
 * @param url - The monitor's URL.
 * @returns The target to show.
 */
export function shortTarget(url: string): string {
  return url.replace(/^https:\/\//, '');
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

/** The groups the monitor list is drawn in. */
export type MonitorGroupKey = 'attention' | 'waiting' | 'quiet' | 'paused';

/** The groups in the order they are read, each with the states it holds. */
const GROUPS: readonly {
  readonly key: MonitorGroupKey;
  readonly title: string;
  readonly states: readonly DisplayState[];
}[] = [
  { key: 'attention', title: 'Needs a look', states: ['down', 'degraded'] },
  { key: 'waiting', title: 'Waiting', states: ['unknown'] },
  { key: 'quiet', title: 'Quiet', states: ['up'] },
  { key: 'paused', title: 'Paused', states: ['paused'] },
];

/** Monitors that share a place in the list. */
export interface MonitorGroup {
  readonly key: MonitorGroupKey;
  readonly title: string;
  readonly monitors: readonly Monitor[];
}

/**
 * Groups monitors by state: those that need a look, then those waiting on a
 * first check, up and paused. Within a group the API's order is kept, which
 * puts down before degraded.
 *
 * @param monitors - The monitors loaded so far.
 * @returns The groups that hold at least one monitor, in reading order.
 */
export function groupMonitors(
  monitors: readonly Monitor[]
): readonly MonitorGroup[] {
  return GROUPS.map(({ key, title, states }) => ({
    key,
    title,
    monitors: monitors.filter((monitor) =>
      states.includes(displayState(monitor))
    ),
  })).filter((group) => group.monitors.length > 0);
}

/**
 * Words the size of a group. While pages remain it is only how many are
 * shown, because the rest may hold more of the same state.
 *
 * @param count - How many of the group's monitors are loaded.
 * @param hasMore - Whether more pages remain.
 * @returns Such as `3`, or `3 shown` while pages remain.
 */
export function describeGroupCount(count: number, hasMore: boolean): string {
  return hasMore ? `${String(count)} shown` : String(count);
}

/** How much of the monitor list has loaded. */
export interface ListProgress {
  /** Whether more pages remain. */
  readonly hasMore: boolean;
  /** Whether the latest read failed. */
  readonly hasFailed: boolean;
}

/**
 * What the list may say about a night with nothing wrong: `all` once every
 * monitor is loaded, `shown` while it can speak only for those loaded, and
 * `none` when it may say nothing.
 */
export type QuietClaim = 'all' | 'shown' | 'none';

/**
 * Decides what the list may claim. It is never quiet with a monitor down or
 * degraded, or with none up, and never all quiet while pages remain or after
 * a failed read.
 *
 * @param monitors - The monitors loaded so far.
 * @param progress - Whether pages remain and whether the latest read failed.
 * @returns The strongest claim that is true.
 */
export function quietClaim(
  monitors: readonly Pick<Monitor, 'paused' | 'state'>[],
  { hasMore, hasFailed }: ListProgress
): QuietClaim {
  const states = new Set(monitors.map(displayState));
  if (!states.has('up') || states.has('down') || states.has('degraded')) {
    return 'none';
  }
  if (hasMore) {
    return 'shown';
  }
  return hasFailed ? 'none' : 'all';
}
