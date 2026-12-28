/** The org's monitors, as the components maintenance can cover. */

import { useAllPages } from '@webbpulse/api-client/react';

import { useWatchlampApi } from '../api/context';
import type { Monitor } from '../api/schemas';

/** The most monitors the API lists on one page. */
const PAGE_LIMIT = 100;

/**
 * Reads every monitor of the org, since a partial list would hide or misname
 * monitors that exist.
 *
 * @returns The monitors, or null until the last page is in, and the failure.
 */
export function useAllMonitors() {
  const api = useWatchlampApi();
  return useAllPages<Monitor>({
    reason: 'completeness-critical',
    queryKey: ['maintenance', 'components', api.source],
    getKey: (monitor) => monitor.monitor_id,
    fetchPage: async (cursor, { signal }) => {
      const page = await api.listMonitors({
        cursor,
        limit: PAGE_LIMIT,
        signal,
      });
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
  });
}
