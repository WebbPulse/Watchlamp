/**
 * The org's monitors, for choosing which ones a status page shows.
 */

import { useAllPages } from '@webbpulse/api-client/react';

import { useWatchlampApi } from '../../api/context';
import type { Monitor } from '../../api/schemas';

/** The most monitors the API returns in one page. */
const MONITOR_CHOICE_PAGE_SIZE = 100;

/** What {@link useMonitorChoices} returns. */
export interface MonitorChoices {
  /** Every monitor, or null until all are read. */
  readonly monitors: readonly Monitor[] | null;
  /** Why they could not be read, or null. */
  readonly error: unknown;
  /** Reads them again. */
  readonly refetch: () => void;
}

/**
 * Reads every monitor, because a picker missing some would look as if they
 * did not exist.
 *
 * @returns The monitors.
 */
export function useMonitorChoices(): MonitorChoices {
  const api = useWatchlampApi();
  const { items, error, refetch } = useAllPages<Monitor>({
    reason: 'completeness-critical',
    queryKey: ['monitor-choices', api.source],
    fetchPage: async (cursor, { signal }) => {
      const page = await api.listMonitors({
        cursor,
        signal,
        limit: MONITOR_CHOICE_PAGE_SIZE,
      });
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
    getKey: (monitor) => monitor.monitor_id,
  });
  return { monitors: items, error: error ?? null, refetch };
}
