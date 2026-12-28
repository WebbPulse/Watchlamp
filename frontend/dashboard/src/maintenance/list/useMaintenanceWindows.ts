/** The maintenance list, read page by page. */

import { getErrorCode } from '@webbpulse/api-client';
import { usePagedList } from '@webbpulse/api-client/react';
import { useCallback, useEffect, useState } from 'react';

import type { WatchlampApi } from '../../api/client';
import { totalOf, type ListTotal } from '../../api/listTotal';
import type { MaintenanceWindow } from '../schemas';

/** What {@link useMaintenanceWindows} returns. */
export interface MaintenanceWindows {
  /** The windows loaded so far, or null before page one. */
  readonly windows: readonly MaintenanceWindow[] | null;
  /** Whether more pages remain. */
  readonly hasMore: boolean;
  /** Whether a later page is in flight. */
  readonly isFetchingNext: boolean;
  /** The last failure worth showing, or null. */
  readonly error: unknown;
  /** The total the API reported, if it reported one. */
  readonly total: ListTotal | null;
  /** Reads the next page. */
  readonly fetchNext: () => void;
  /** Starts again from page one. */
  readonly refetch: () => void;
}

/**
 * Reads the maintenance list. Its rows are dropped when the list closes, so a
 * window just cancelled or moved never shows as it was. A cursor the API no
 * longer accepts starts the list again without surfacing an error.
 *
 * @param api - The client to read through.
 * @returns The list and the controls to read more.
 */
export function useMaintenanceWindows(api: WatchlampApi): MaintenanceWindows {
  const [total, setTotal] = useState<ListTotal | null>(null);
  const fetchPage = useCallback(
    async (cursor: string | undefined, { signal }: { signal: AbortSignal }) => {
      const page = await api.maintenance.list({ cursor, signal });
      signal.throwIfAborted();
      if (cursor === undefined) {
        setTotal(totalOf(page));
      }
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
    [api]
  );
  const { items, hasMore, isFetchingNext, error, fetchNext, refetch } =
    usePagedList<MaintenanceWindow>({
      fetchPage,
      queryKey: ['maintenance', 'list', api.source],
      getKey: (window) => window.maintenance_id,
      cacheTimeMs: 0,
    });

  const isCursorRejected =
    items !== null && getErrorCode(error) === 'INVALID_CURSOR';
  useEffect(() => {
    if (isCursorRejected) {
      refetch();
    }
  }, [isCursorRejected, refetch]);

  return {
    windows: items,
    hasMore,
    isFetchingNext,
    error: isCursorRejected ? null : (error ?? null),
    total,
    fetchNext,
    refetch,
  };
}
