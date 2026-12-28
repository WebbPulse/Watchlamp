/** Keeps the cached monitor reads in step with a change made here. */

import {
  invalidateQueries,
  setPolledQueryData,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { z } from 'zod';

import { monitorSchema, type Monitor } from '../api/schemas';
import type { DataSource } from '../config';

/** The part of a cached paged list that a change here rewrites. */
const cachedListSchema = z.looseObject({ items: z.array(monitorSchema) });

/**
 * The cache key the monitor list is read under.
 *
 * @param source - Where the data comes from.
 * @returns The key.
 */
function listKey(source: DataSource): QueryKey {
  return ['monitors', source];
}

/**
 * Has every monitor list read again.
 *
 * @param source - Where the data comes from.
 */
export function refreshMonitorList(source: DataSource): void {
  invalidateQueries(listKey(source));
}

/**
 * Rewrites the items of the cached monitor list, if there is one, then has it
 * read again.
 *
 * @param source - Where the data comes from.
 * @param change - Answers the new items.
 */
function changeList(
  source: DataSource,
  change: (monitors: Monitor[]) => Monitor[]
): void {
  setPolledQueryData(listKey(source), (previous) => {
    const list = cachedListSchema.safeParse(previous);
    return list.success
      ? { ...list.data, items: change(list.data.items) }
      : undefined;
  });
  refreshMonitorList(source);
}

/**
 * Caches a monitor the API just returned, for its own page and in the list,
 * so the next action on it sends its new version. The list is read again,
 * since the monitor's state decides its place there.
 *
 * @param source - Where the data comes from.
 * @param monitor - The monitor as stored.
 */
export function cacheMonitor(source: DataSource, monitor: Monitor): void {
  setPolledQueryData<Monitor>(
    ['monitor', source, monitor.monitor_id],
    () => monitor
  );
  changeList(source, (monitors) =>
    monitors.map((item) =>
      item.monitor_id === monitor.monitor_id ? monitor : item
    )
  );
}

/**
 * Drops a deleted monitor from the cached list, so it is not drawn while the
 * list is read again.
 *
 * @param source - Where the data comes from.
 * @param monitorId - The deleted monitor's ID.
 */
export function uncacheMonitor(source: DataSource, monitorId: string): void {
  changeList(source, (monitors) =>
    monitors.filter((monitor) => monitor.monitor_id !== monitorId)
  );
}
