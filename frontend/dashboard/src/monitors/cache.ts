/** Keeps the cached monitor reads in step with a change made here. */

import {
  invalidateQueries,
  setPolledQueryData,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { z } from 'zod';

import { monitorSchema, type Monitor } from '../api/schemas';
import type { DataSource } from '../config';

/** The part of a cached paged list that a deletion changes. */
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
 * Caches a monitor the API just returned for its own page, and has the lists
 * read again, since its state decides its place in them.
 *
 * @param source - Where the data comes from.
 * @param monitor - The monitor as stored.
 */
export function cacheMonitor(source: DataSource, monitor: Monitor): void {
  setPolledQueryData<Monitor>(
    ['monitor', source, monitor.monitor_id],
    () => monitor
  );
  refreshMonitorList(source);
}

/**
 * Drops a deleted monitor from the cached list, so it is not drawn while the
 * list is read again.
 *
 * @param source - Where the data comes from.
 * @param monitorId - The deleted monitor's ID.
 */
export function uncacheMonitor(source: DataSource, monitorId: string): void {
  setPolledQueryData(listKey(source), (previous) => {
    const list = cachedListSchema.safeParse(previous);
    return list.success
      ? {
          ...list.data,
          items: list.data.items.filter(
            (monitor) => monitor.monitor_id !== monitorId
          ),
        }
      : undefined;
  });
  refreshMonitorList(source);
}
