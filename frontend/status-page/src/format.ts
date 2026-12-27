import type { BarStatus, ComponentStatus, IncidentStatus } from './status';

/** Headline shown for each overall page status. */
export const OVERALL_LABELS: Readonly<Record<ComponentStatus, string>> = {
  operational: 'All systems operational',
  degraded: 'Some systems are degraded',
  outage: 'Some systems are down',
  maintenance: 'Maintenance in progress',
  unknown: 'Status unknown',
};

/** Label shown for each component status. */
export const COMPONENT_LABELS: Readonly<Record<ComponentStatus, string>> = {
  operational: 'Operational',
  degraded: 'Degraded',
  outage: 'Outage',
  maintenance: 'Maintenance',
  unknown: 'Unknown',
};

/** Label shown for each incident status. */
export const INCIDENT_LABELS: Readonly<Record<IncidentStatus, string>> = {
  investigating: 'Investigating',
  identified: 'Identified',
  monitoring: 'Monitoring',
  resolved: 'Resolved',
};

/**
 * Formats an uptime percentage for display.
 *
 * @param uptime - The percentage, or null when there is no data.
 * @returns The formatted value.
 */
export function formatUptime(uptime: number | null): string {
  return uptime === null ? 'No data' : `${uptime.toFixed(2)}%`;
}

/**
 * Describes one day's bar for its tooltip and accessible name.
 *
 * @param day - The ISO date.
 * @param uptime - The day's uptime, or null.
 * @param status - The bar's status.
 * @returns The description.
 */
export function describeBar(
  day: string,
  uptime: number | null,
  status: BarStatus
): string {
  return status === 'no_data'
    ? `${day}: no data`
    : `${day}: ${formatUptime(uptime)}`;
}

/**
 * Formats an ISO timestamp in the viewer's locale and UTC, so every viewer reads the same time.
 *
 * @param iso - The timestamp.
 * @returns The formatted time.
 */
export function formatTime(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) {
    return iso;
  }
  const formatted = new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'UTC',
  }).format(at);
  return `${formatted} UTC`;
}

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/**
 * Formats a count with its unit, singular for one.
 *
 * @param count - The whole count.
 * @param unit - The singular unit.
 * @returns The count and unit, such as `3 hours`.
 */
function plural(count: number, unit: string): string {
  return `${count} ${unit}${count === 1 ? '' : 's'}`;
}

/**
 * Describes an age in words, rounded down to its largest whole unit.
 *
 * @param ageMs - The age in milliseconds.
 * @returns Text such as `just now`, `4 minutes ago`, `2 hours ago` or `3 days ago`.
 */
export function formatAge(ageMs: number): string {
  if (ageMs < MINUTE_MS) {
    return 'just now';
  }
  if (ageMs < HOUR_MS) {
    return `${plural(Math.floor(ageMs / MINUTE_MS), 'minute')} ago`;
  }
  if (ageMs < 2 * DAY_MS) {
    return `${plural(Math.floor(ageMs / HOUR_MS), 'hour')} ago`;
  }
  return `${plural(Math.floor(ageMs / DAY_MS), 'day')} ago`;
}

/**
 * Formats an ISO date for a day's detail, in UTC so every viewer reads the same day.
 *
 * @param day - The ISO date, such as `2026-12-09`.
 * @returns The date with its weekday, or the input when it is not a date.
 */
export function formatDay(day: string): string {
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime())) {
    return day;
  }
  return new Intl.DateTimeFormat(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(at);
}
