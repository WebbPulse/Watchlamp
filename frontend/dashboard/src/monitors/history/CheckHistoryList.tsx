import { formatCount, getErrorCode } from '@webbpulse/api-client';
import { useInfiniteList } from '@webbpulse/api-client/react';
import { useEffect } from 'react';

import { useWatchlampApi } from '../../api/context';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { CHECK_RETENTION_DAYS, type CheckFilter } from '../checks/api';
import { checkKey } from '../checks/words';
import { MonitorNotFound } from '../MonitorNotFound';
import { isNotFound } from '../readErrors';
import { CheckRow } from './CheckRow';

/** How many checks each page asks for. */
export const CHECKS_PER_PAGE = 50;

/** Props for {@link CheckHistoryList}. */
export interface CheckHistoryListProps {
  /** The monitor's ID. */
  readonly monitorId: string;
  /** Which checks to list. */
  readonly filter: CheckFilter;
}

/**
 * Every stored check that passes the filters, newest first, read on as the
 * end of the list comes into view. The API may answer a filtered page with
 * few or no checks and more to come, so the list only says it is empty once
 * the last page is read. A cursor the API no longer accepts starts the list
 * again.
 *
 * @param props - The monitor and the filters.
 * @returns The list, or its loading, empty or error state.
 */
export function CheckHistoryList({ monitorId, filter }: CheckHistoryListProps) {
  const { checks, source } = useWatchlampApi();
  const { outcome, region } = filter;
  const list = useInfiniteList({
    queryKey: [
      'monitor-checks',
      source,
      monitorId,
      outcome ?? null,
      region ?? null,
    ],
    fetchPage: async (cursor, { signal }) => {
      const page = await checks.list(monitorId, {
        outcome,
        region,
        cursor,
        limit: CHECKS_PER_PAGE,
        signal,
      });
      return {
        items: page.items,
        next_cursor: page.next_cursor ?? null,
        total: page.total ?? null,
        total_is_lower_bound: page.total_is_lower_bound ?? false,
      };
    },
    getKey: checkKey,
  });
  const { items, error, hasMore, refetch } = list;

  const isCursorRejected =
    items !== null && getErrorCode(error) === 'INVALID_CURSOR';
  useEffect(() => {
    if (isCursorRejected) {
      refetch();
    }
  }, [isCursorRejected, refetch]);

  const hasFailed = error !== null && error !== undefined && !isCursorRejected;
  if (hasFailed && isNotFound(error)) {
    return <MonitorNotFound />;
  }
  if (items === null) {
    return hasFailed ? (
      <ErrorState
        error={error}
        fallback="The checks could not be loaded."
        onRetry={list.retry}
      />
    ) : (
      <LoadingState label="Loading checks" rows={8} />
    );
  }
  if (items.length === 0 && !hasMore && !hasFailed) {
    const isFiltered = outcome !== undefined || region !== undefined;
    return (
      <EmptyMessage
        title={isFiltered ? 'No matching checks' : 'No checks stored'}
        message={`Checks are kept for ${String(CHECK_RETENTION_DAYS)} days. ${
          isFiltered
            ? 'None in that time passes these filters.'
            : 'None ran in that time.'
        }`}
      />
    );
  }
  const count = formatCount(list);
  return (
    <>
      <p className="wl-list-count" data-testid="check-count" aria-live="polite">
        {count} {count === '1' ? 'check' : 'checks'}
      </p>
      {items.length === 0 ? null : (
        <ul className="wl-card wl-check-list wl-check-history">
          {items.map((check) => (
            <li key={checkKey(check)}>
              <CheckRow check={check} />
            </li>
          ))}
        </ul>
      )}
      {hasFailed ? (
        <ErrorState
          error={error}
          fallback="More checks could not be loaded."
          onRetry={list.retry}
        />
      ) : hasMore ? (
        <div ref={list.sentinelRef}>
          <LoadingState label="Loading more checks" rows={2} />
        </div>
      ) : null}
    </>
  );
}
