/**
 * The size of a whole list as the API reports it on the first page, kept
 * beside the list's rows in the shared query cache.
 */

import {
  getPolledQueryData,
  retainPolledQuery,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { useCallback, useEffect, useState } from 'react';
import { z } from 'zod';

import type { DataSource } from '../config';

/** What the API said about the size of the whole list. */
export interface ListTotal {
  /** The number of rows counted. */
  readonly total: number;
  /** Whether the count stopped at its budget, so there may be more. */
  readonly isLowerBound: boolean;
}

/** The total as the shared query cache holds it. */
const cachedTotalSchema: z.ZodType<ListTotal | null> = z
  .object({ total: z.number(), isLowerBound: z.boolean() })
  .nullable();

/** The total fields a list page may carry. */
interface CountedPage {
  /** The total, on the first page only. */
  readonly total?: number | null | undefined;
  /** Whether the total is a lower bound. */
  readonly total_is_lower_bound?: boolean | undefined;
}

/**
 * Reads the total off page one.
 *
 * @param page - Page one.
 * @returns The total, or null when the API reported none.
 */
export function totalOf(page: CountedPage): ListTotal | null {
  return page.total === undefined || page.total === null
    ? null
    : {
        total: page.total,
        isLowerBound: page.total_is_lower_bound ?? false,
      };
}

/**
 * The shared cache key a list's total is kept under, beside the list's rows.
 *
 * @param list - The list's name, the first part of its query key.
 * @param source - The source the client reads from.
 * @param filter - What narrows the list, empty for the whole of it.
 * @returns The key.
 */
function totalKeyOf(
  list: string,
  source: DataSource,
  filter: string
): readonly string[] {
  return filter === ''
    ? [list, source, 'total']
    : [list, source, 'total', filter];
}

/**
 * Keeps the last total the API reported in the shared query cache, so a list
 * reopened from its cached rows still knows it.
 *
 * @param list - The list's name, the first part of its query key.
 * @param source - The source the client reads from.
 * @param filter - What narrows the list, so each filter keeps its own total.
 *   The total is looked up once, so mount the list again to change it.
 * @returns The total, or null when none is known, and its setter.
 */
export function useCachedTotal(
  list: string,
  source: DataSource,
  filter = ''
): readonly [ListTotal | null, (total: ListTotal | null) => void] {
  const [total, setTotal] = useState<ListTotal | null>(
    () =>
      getPolledQueryData(totalKeyOf(list, source, filter), cachedTotalSchema) ??
      null
  );
  useEffect(
    () => retainPolledQuery(totalKeyOf(list, source, filter)),
    [list, source, filter]
  );
  const keepTotal = useCallback(
    (next: ListTotal | null) => {
      setTotal(next);
      setPolledQueryData(totalKeyOf(list, source, filter), next);
    },
    [list, source, filter]
  );
  return [total, keepTotal];
}
