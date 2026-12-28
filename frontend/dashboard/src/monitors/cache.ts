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

/** The filters whose lists were read since the page loaded, '' for none. */
const listedFilters = new Set<string>(['']);

/**
 * The cache key a monitor list is read under.
 *
 * @param source - Where the data comes from.
 * @param filter - The filter's name, empty for the unfiltered list.
 * @returns The key.
 */
export function monitorListKey(source: DataSource, filter: string): QueryKey {
  return filter === ''
    ? ['monitors', source]
    : ['monitors', source, 'filtered', filter];
}

/**
 * Has later changes reach the list a filter reads. The query cache matches
 * whole keys only, so each filter's list has to be known by name.
 *
 * @param filter - The filter's name.
 */
export function trackMonitorList(filter: string): void {
  listedFilters.add(filter);
}

/**
 * The cache keys of every monitor list read so far.
 *
 * @param source - Where the data comes from.
 * @returns The keys.
 */
function listKeys(source: DataSource): QueryKey[] {
  return [...listedFilters].map((filter) => monitorListKey(source, filter));
}

/**
 * Has every monitor list read again.
 *
 * @param source - Where the data comes from.
 */
export function refreshMonitorList(source: DataSource): void {
  for (const key of listKeys(source)) {
    invalidateQueries(key);
  }
}

/**
 * Rewrites the items of each cached monitor list, then has them read again.
 *
 * @param source - Where the data comes from.
 * @param change - Answers the new items.
 */
function changeList(
  source: DataSource,
  change: (monitors: Monitor[]) => Monitor[]
): void {
  for (const key of listKeys(source)) {
    setPolledQueryData(key, (previous) => {
      const list = cachedListSchema.safeParse(previous);
      return list.success
        ? { ...list.data, items: change(list.data.items) }
        : undefined;
    });
  }
  refreshMonitorList(source);
}

/**
 * Caches a monitor the API just returned, for its own page and in the lists,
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
 * Drops a deleted monitor from the cached lists, so it is not drawn while they
 * are read again.
 *
 * @param source - Where the data comes from.
 * @param monitorId - The deleted monitor's ID.
 */
export function uncacheMonitor(source: DataSource, monitorId: string): void {
  changeList(source, (monitors) =>
    monitors.filter((monitor) => monitor.monitor_id !== monitorId)
  );
}
