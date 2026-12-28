/** The incident lists, read page by page as they scroll. */

import { getErrorCode } from '@webbpulse/api-client';
import {
  invalidateQueries,
  useInfiniteList,
  type InfiniteListResult,
} from '@webbpulse/api-client/react';
import { useEffect } from 'react';

import { useWatchlampApi } from '../api/context';
import { totalOf, useCachedTotal } from '../api/listTotal';
import type { DataSource } from '../config';
import type { IncidentState } from './api';
import type { Incident } from './schemas';

/** How often a list rereads its first page, in milliseconds. */
const INCIDENTS_POLL_MS = 30_000;

/** The first part of the key every incident list is cached under. */
export const INCIDENTS_KEY = 'incidents';

/**
 * Rereads both incident lists, after an incident was declared or updated.
 *
 * @param source - The source the client reads from.
 */
export function refreshIncidentLists(source: DataSource): void {
  invalidateQueries([
    [INCIDENTS_KEY, source, 'open'],
    [INCIDENTS_KEY, source, 'resolved'],
  ]);
}

/**
 * Reads the org's open or resolved incidents, newest first. A cursor the API
 * no longer accepts starts the list again from page one without an error, and
 * the count is kept with the rows, so a list reopened from its cached rows
 * still shows it.
 *
 * @param state - Which incidents to read.
 * @returns The list, its count and the sentinel that reads on.
 */
export function useIncidents(
  state: IncidentState
): InfiniteListResult<Incident> {
  const api = useWatchlampApi();
  const [total, keepTotal] = useCachedTotal(
    `${INCIDENTS_KEY}-${state}`,
    api.source
  );
  const list = useInfiniteList<Incident>({
    queryKey: [INCIDENTS_KEY, api.source, state],
    fetchPage: async (cursor, { signal }) => {
      const page = await api.incidents.list({ state, cursor, signal });
      signal.throwIfAborted();
      if (cursor === undefined) {
        keepTotal(totalOf(page));
      }
      return page;
    },
    getKey: (incident) => incident.incident_id,
    refetchInterval: INCIDENTS_POLL_MS,
  });

  const { items, error, refetch } = list;
  const isCursorRejected =
    items !== null && getErrorCode(error) === 'INVALID_CURSOR';
  useEffect(() => {
    if (isCursorRejected) {
      refetch();
    }
  }, [isCursorRejected, refetch]);

  return {
    ...list,
    error: isCursorRejected ? null : error,
    total: total?.total ?? null,
    totalIsLowerBound: total?.isLowerBound ?? false,
  };
}
