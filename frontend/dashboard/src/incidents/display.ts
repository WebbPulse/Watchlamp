/** How an incident reads on screen. */

import type { Incident, IncidentSeverity, IncidentStatus } from './schemas';

/** The word for each severity. */
export const SEVERITY_LABELS: Readonly<Record<IncidentSeverity, string>> = {
  critical: 'Critical',
  error: 'Error',
  warning: 'Warning',
  info: 'Info',
};

/** The word for each status. */
export const STATUS_LABELS: Readonly<Record<IncidentStatus, string>> = {
  investigating: 'Investigating',
  identified: 'Identified',
  monitoring: 'Monitoring',
  resolved: 'Resolved',
};

/** The most components a row names before it counts the rest. */
const NAMED_COMPONENTS = 3;

/** Monitor names by ID, or null while they are not known. */
export type MonitorNames = ReadonlyMap<string, string> | null;

/**
 * Words where an incident came from.
 *
 * @param incident - The incident.
 * @param names - The monitors' names.
 * @returns Such as `Detected by Checkout API` or `Declared manually`.
 */
export function describeSource(
  incident: Pick<Incident, 'source' | 'monitor_id'>,
  names: MonitorNames
): string {
  if (incident.source === 'manual' || incident.monitor_id === null) {
    return 'Declared manually';
  }
  const name = names?.get(incident.monitor_id);
  return name === undefined ? 'Detected by a monitor' : `Detected by ${name}`;
}

/**
 * Words which components an incident affects. Until the names are known, or
 * when a monitor no longer exists, it counts rather than showing raw IDs.
 *
 * @param components - The affected monitors' IDs.
 * @param names - The monitors' names.
 * @returns Such as `Affects Search, Docs and 2 more`.
 */
export function describeComponents(
  components: readonly string[],
  names: MonitorNames
): string {
  if (components.length === 0) {
    return 'No components';
  }
  const known = components.flatMap((id) => names?.get(id) ?? []);
  const shown = known.slice(0, NAMED_COMPONENTS);
  const rest = components.length - shown.length;
  if (shown.length === 0) {
    return `Affects ${String(rest)} ${rest === 1 ? 'component' : 'components'}`;
  }
  return rest === 0
    ? `Affects ${shown.join(', ')}`
    : `Affects ${shown.join(', ')} and ${String(rest)} more`;
}
