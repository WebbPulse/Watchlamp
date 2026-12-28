/**
 * How the status page list reads on screen.
 */

import { formatCount } from '@webbpulse/api-client';

import type { ListTotal } from '../api/listTotal';

/**
 * Words the size of the status page list: the API's total when it gave one,
 * and otherwise only how many are shown, never called a total.
 *
 * @param loaded - How many status pages are loaded.
 * @param hasMore - Whether more pages remain.
 * @param total - The total the API reported, if it reported one.
 * @returns The count line.
 */
export function describePageCount(
  loaded: number,
  hasMore: boolean,
  total: ListTotal | null
): string {
  if (total === null) {
    return hasMore
      ? `${String(loaded)} shown, more to load`
      : `${String(loaded)} shown`;
  }
  const count = formatCount({
    total: total.total,
    totalIsLowerBound: total.isLowerBound,
    loadedCount: loaded,
    hasMore,
  });
  return `${count} ${total.total === 1 && !total.isLowerBound ? 'status page' : 'status pages'}`;
}

/**
 * Words how many components a status page shows.
 *
 * @param count - The number of components.
 * @returns Such as `No components`, `1 component` or `4 components`.
 */
export function describeComponentCount(count: number): string {
  if (count === 0) {
    return 'No components';
  }
  return count === 1 ? '1 component' : `${String(count)} components`;
}
