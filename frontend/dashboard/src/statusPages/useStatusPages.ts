/**
 * The status page list, read page by page.
 */

import { getErrorCode } from '@webbpulse/api-client';
import { usePagedList } from '@webbpulse/api-client/react';
import { useCallback, useEffect } from 'react';

import type { WatchlampApi } from '../api/client';
import { totalOf, useCachedTotal, type ListTotal } from '../api/listTotal';
import type { StatusPage } from '../api/schemas';

/** What {@link useStatusPages} returns. */
export interface StatusPages {
  /** The status pages loaded so far, or null before page one. */
  readonly pages: readonly StatusPage[] | null;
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
 * The query key the status page list is cached under.
 *
 * @param source - The source the client reads from.
 * @returns The key.
 */
export function statusPagesKey(
  source: WatchlampApi['source']
): readonly string[] {
  return ['status-pages', source];
}

/**
 * Reads the status page list. A cursor the API no longer accepts starts the
 * list again from page one without surfacing an error.
 *
 * @param api - The client to read through.
 * @returns The list and the controls to read more.
 */
export function useStatusPages(api: WatchlampApi): StatusPages {
  const [total, keepTotal] = useCachedTotal('status-pages', api.source);
  const fetchPage = useCallback(
    async (cursor: string | undefined, { signal }: { signal: AbortSignal }) => {
      const page = await api.statusPages.list({ cursor, signal });
      signal.throwIfAborted();
      if (cursor === undefined) {
        keepTotal(totalOf(page));
      }
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
    [api, keepTotal]
  );
  const { items, hasMore, isFetchingNext, error, fetchNext, refetch } =
    usePagedList<StatusPage>({
      fetchPage,
      queryKey: statusPagesKey(api.source),
      getKey: (page) => page.page_id,
    });

  const isCursorRejected =
    items !== null && getErrorCode(error) === 'INVALID_CURSOR';
  useEffect(() => {
    if (isCursorRejected) {
      refetch();
    }
  }, [isCursorRejected, refetch]);

  return {
    pages: items,
    hasMore,
    isFetchingNext,
    error: isCursorRejected ? null : (error ?? null),
    total,
    fetchNext,
    refetch,
  };
}
