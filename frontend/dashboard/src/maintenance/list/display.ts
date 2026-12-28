/** How the maintenance list reads on screen. */

import { formatCount } from '@webbpulse/api-client';

import type { ListTotal } from '../../api/listTotal';
import type { MaintenanceWindow } from '../schemas';

/** How many component names a row spells out. */
const NAMED_COMPONENTS = 3;

/** What stands in for the name of a monitor that is gone. */
const UNLISTED = 'Monitor no longer listed';

/**
 * Words the size of the list: the API's total when it gave one, and otherwise
 * only how many are shown, never called a total.
 *
 * @param loaded - How many windows are loaded.
 * @param hasMore - Whether more pages remain.
 * @param total - The total the API reported, if it reported one.
 * @returns The count line.
 */
export function describeWindowCount(
  loaded: number,
  hasMore: boolean,
  total: ListTotal | null
): string {
  if (total === null) {
    return hasMore ? `${loaded} shown, more to load` : `${loaded} shown`;
  }
  const count = formatCount({
    total: total.total,
    totalIsLowerBound: total.isLowerBound,
    loadedCount: loaded,
    hasMore,
  });
  const isOne = total.total === 1 && !total.isLowerBound;
  return `${count} ${isOne ? 'maintenance window' : 'maintenance windows'}`;
}

/**
 * Words the size of a phase's group. While pages remain it is only how many
 * are shown, because the rest may hold more of the same phase.
 *
 * @param count - How many of the group's windows are loaded.
 * @param hasMore - Whether more pages remain.
 * @returns Such as `3`, or `3 shown` while pages remain.
 */
export function describePhaseCount(count: number, hasMore: boolean): string {
  return hasMore ? `${count} shown` : String(count);
}

/**
 * Writes when a window runs, in the viewer's timezone. A window within one
 * day names the day once.
 *
 * @param window - The window.
 * @param locale - The locale. Defaults to the viewer's.
 * @returns Such as `Feb 2, 2027, 5:00 – 6:30 PM`.
 */
export function formatWindowTimes(
  window: Pick<MaintenanceWindow, 'starts_at' | 'ends_at'>,
  locale?: string
): string {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).formatRange(new Date(window.starts_at), new Date(window.ends_at));
}

/**
 * Names the components a window covers, the first few in full. Until the
 * names are known it only counts them.
 *
 * @param components - The monitors' IDs.
 * @param names - The monitors' names by ID, or null while unknown.
 * @returns Such as `Checkout API, Search and 2 more`, or `4 components`.
 */
export function describeComponents(
  components: readonly string[],
  names: ReadonlyMap<string, string> | null
): string {
  if (names === null) {
    return components.length === 1
      ? '1 component'
      : `${components.length} components`;
  }
  const named = components
    .slice(0, NAMED_COMPONENTS)
    .map((id) => names.get(id) ?? UNLISTED)
    .join(', ');
  const rest = components.length - NAMED_COMPONENTS;
  return rest > 0 ? `${named} and ${rest} more` : named;
}
