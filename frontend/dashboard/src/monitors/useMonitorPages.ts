/**
 * The monitor list as the page draws it: the pages read so far in the API's
 * order, with page one read again before the list may say nothing is down.
 */

import { getErrorCode } from '@webbpulse/api-client';
import {
  getPolledQueryData,
  retainPolledQuery,
  setPolledQueryData,
  usePagedList,
} from '@webbpulse/api-client/react';
import { useCallback, useEffect, useState } from 'react';
import { z } from 'zod';

import type { WatchlampApi } from '../api/client';
import type { Monitor, MonitorPage } from '../api/schemas';
import { quietClaim, type ListTotal, type QuietClaim } from './display';

/** The code the API answers with when it no longer accepts a cursor. */
const INVALID_CURSOR = 'INVALID_CURSOR';

/** The total as the shared query cache holds it. */
const cachedTotalSchema: z.ZodType<ListTotal | null> = z
  .object({ total: z.number(), isLowerBound: z.boolean() })
  .nullable();

/** Page one as it was read again. */
interface FreshHead {
  /** Its monitors that no later read has replaced. */
  readonly items: readonly Monitor[];
  /** Whether it was the whole list. */
  readonly isWholeList: boolean;
}

/** One attempt to read page one again. */
interface HeadCheck {
  /** The loaded rows the attempt was made for. */
  readonly rows: readonly Monitor[];
  /** Whether page one was read. */
  readonly succeeded: boolean;
}

/** What {@link useMonitorPages} returns. */
export interface MonitorPages {
  /** The monitors loaded so far in the API's order, or null before page one. */
  readonly monitors: readonly Monitor[] | null;
  /** Whether more pages remain. */
  readonly hasMore: boolean;
  /** Whether a later page is in flight. */
  readonly isFetchingNext: boolean;
  /** The last failure worth showing, or null. */
  readonly error: unknown;
  /** The total the API reported, if it reported one. */
  readonly total: ListTotal | null;
  /** What the list may say about nothing being down. */
  readonly claim: QuietClaim;
  /** Reads the next page. */
  readonly fetchNext: () => void;
  /** Starts again from page one. */
  readonly refetch: () => void;
}

/**
 * Reads the total off page one.
 *
 * @param page - Page one.
 * @returns The total, or null when the API reported none.
 */
function totalOf(page: MonitorPage): ListTotal | null {
  return page.total === undefined || page.total === null
    ? null
    : {
        total: page.total,
        isLowerBound: page.total_is_lower_bound ?? false,
      };
}

/**
 * The shared cache key the total is kept under, beside the list's rows.
 *
 * @param source - The source the client reads from.
 * @returns The key.
 */
function totalKeyOf(source: WatchlampApi['source']): readonly string[] {
  return ['monitors', source, 'total'];
}

/**
 * Keeps the last total the API reported in the shared query cache, so a list
 * reopened from its cached rows still knows it.
 *
 * @param source - The source the client reads from.
 * @returns The total, or null when none is known, and its setter.
 */
function useCachedTotal(
  source: WatchlampApi['source']
): readonly [ListTotal | null, (total: ListTotal | null) => void] {
  const [total, setTotal] = useState<ListTotal | null>(
    () => getPolledQueryData(totalKeyOf(source), cachedTotalSchema) ?? null
  );
  useEffect(() => retainPolledQuery(totalKeyOf(source)), [source]);
  const keepTotal = useCallback(
    (next: ListTotal | null) => {
      setTotal(next);
      setPolledQueryData(totalKeyOf(source), next);
    },
    [source]
  );
  return [total, keepTotal];
}

/**
 * Puts a freshly read page one ahead of the rows already loaded. Both are in
 * the API's order, and a monitor in both keeps its place in the fresh page.
 *
 * @param head - The fresh page one, or null when there is none.
 * @param rows - The rows loaded page by page.
 * @returns The rows to draw.
 */
function withFreshHead(
  head: FreshHead | null,
  rows: readonly Monitor[]
): readonly Monitor[] {
  if (head === null) {
    return rows;
  }
  if (head.isWholeList) {
    return head.items;
  }
  const fresh = new Set(head.items.map((monitor) => monitor.monitor_id));
  return [
    ...head.items,
    ...rows.filter((monitor) => !fresh.has(monitor.monitor_id)),
  ];
}

/**
 * Drops the monitors a later page has just read from the fresh page one, so
 * the newer reading of each is the one drawn.
 *
 * @param head - The fresh page one, or null when there is none.
 * @param page - The later page.
 * @returns The fresh page one without them.
 */
function withoutPage(
  head: FreshHead | null,
  page: MonitorPage
): FreshHead | null {
  if (head === null) {
    return null;
  }
  const newer = new Set(page.items.map((monitor) => monitor.monitor_id));
  return {
    ...head,
    items: head.items.filter((monitor) => !newer.has(monitor.monitor_id)),
  };
}

/**
 * Reads the monitor list page by page.
 *
 * A monitor that goes down after page one was read moves ahead of the cursor,
 * so no later page holds it. Whenever the loaded rows would let the list say
 * nothing is down, page one is therefore read again and merged in first, and
 * the claim stays `none` until that read succeeds. A cursor the API no longer
 * accepts starts the list again from page one without surfacing an error.
 *
 * @param api - The client to read through.
 * @returns The list, what it may claim and the controls to read more.
 */
export function useMonitorPages(api: WatchlampApi): MonitorPages {
  const [total, keepTotal] = useCachedTotal(api.source);
  const [head, setHead] = useState<FreshHead | null>(null);
  const [check, setCheck] = useState<HeadCheck | null>(null);

  const fetchPage = useCallback(
    async (cursor: string | undefined, { signal }: { signal: AbortSignal }) => {
      const page = await api.listMonitors({ cursor, signal });
      signal.throwIfAborted();
      if (cursor === undefined) {
        keepTotal(totalOf(page));
        setHead(null);
      } else {
        setHead((held) => withoutPage(held, page));
      }
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
    [api, keepTotal]
  );
  const { items, hasMore, isFetchingNext, error, fetchNext, refetch } =
    usePagedList<Monitor>({
      fetchPage,
      queryKey: ['monitors', api.source],
      getKey: (monitor) => monitor.monitor_id,
    });

  const isCursorRejected =
    items !== null && getErrorCode(error) === INVALID_CURSOR;
  useEffect(() => {
    if (isCursorRejected) {
      refetch();
    }
  }, [isCursorRejected, refetch]);

  const monitors = items === null ? null : withFreshHead(head, items);
  const remains = hasMore && head?.isWholeList !== true;
  const shownError = isCursorRejected ? null : (error ?? null);
  const candidate =
    monitors === null || isCursorRejected
      ? 'none'
      : quietClaim(monitors, {
          hasMore: remains,
          hasFailed: shownError !== null,
        });
  const isChecked = check !== null && check.rows === items;
  const needsCheck = candidate !== 'none' && !isChecked;

  useEffect(() => {
    if (!needsCheck || items === null) {
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    api.listMonitors({ signal }).then(
      (page) => {
        if (!signal.aborted) {
          keepTotal(totalOf(page));
          setHead({
            items: page.items,
            isWholeList: (page.next_cursor ?? null) === null,
          });
          setCheck({ rows: items, succeeded: true });
        }
      },
      () => {
        if (!signal.aborted) {
          setCheck({ rows: items, succeeded: false });
        }
      }
    );
    return () => {
      controller.abort();
    };
  }, [api, items, keepTotal, needsCheck]);

  return {
    monitors,
    hasMore: remains,
    isFetchingNext,
    error: shownError,
    total,
    claim: isChecked && check.succeeded ? candidate : 'none',
    fetchNext,
    refetch,
  };
}
