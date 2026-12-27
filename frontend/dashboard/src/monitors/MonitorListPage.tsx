import { usePagedList } from '@webbpulse/api-client/react';
import { Button } from '@webbpulse/ui';
import { useCallback, useState } from 'react';

import type { WatchlampApi } from '../api/client';
import { useWatchlampApi } from '../api/context';
import type { Monitor } from '../api/schemas';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import { describeCount, type ListTotal } from './display';
import { MonitorGroups } from './MonitorGroups';

/**
 * Reads the monitor list page by page and keeps the total the first page
 * reported, when the API reports one.
 *
 * @param api - The client to read through.
 * @returns The paged list and the reported total.
 */
function useMonitorPages(api: WatchlampApi) {
  const [total, setTotal] = useState<ListTotal | null>(null);
  const fetchPage = useCallback(
    async (cursor: string | undefined, { signal }: { signal: AbortSignal }) => {
      const page = await api.listMonitors({ cursor, signal });
      if (cursor === undefined) {
        setTotal(
          page.total === undefined || page.total === null
            ? null
            : {
                total: page.total,
                isLowerBound: page.total_is_lower_bound ?? false,
              }
        );
      }
      return { items: page.items, nextCursor: page.next_cursor ?? null };
    },
    [api]
  );
  const list = usePagedList<Monitor>({
    fetchPage,
    queryKey: ['monitors', api.source],
    getKey: (monitor) => monitor.monitor_id,
  });
  return { list, total };
}

/**
 * The list body: loading, error, empty, or the groups with their pager.
 *
 * @returns The list.
 */
function MonitorList() {
  const api = useWatchlampApi();
  const { list, total } = useMonitorPages(api);

  if (list.items === null) {
    if (list.error !== null && list.error !== undefined) {
      return (
        <ErrorState
          error={list.error}
          fallback="The monitors could not be loaded."
          onRetry={list.refetch}
        />
      );
    }
    return <LoadingState label="Loading monitors" rows={8} />;
  }

  if (list.items.length === 0) {
    return (
      <EmptyMessage
        title="No monitors yet"
        message="Monitors you create will be listed here with their current state."
      />
    );
  }

  return (
    <div className="wl-list">
      <p
        className="wl-list-count"
        data-testid="monitor-count"
        aria-live="polite"
      >
        {describeCount(list.items.length, list.hasMore, total)}
      </p>
      <MonitorGroups
        monitors={list.items}
        hasMore={list.hasMore}
        hasFailed={list.error !== null && list.error !== undefined}
      />
      {list.error !== null && list.error !== undefined ? (
        <ErrorState
          error={list.error}
          fallback="The next page of monitors could not be loaded."
          onRetry={list.fetchNext}
        />
      ) : null}
      {list.hasMore ? (
        <div className="wl-pager">
          <Button
            variant="secondary"
            onClick={list.fetchNext}
            loading={list.isFetchingNext}
          >
            Load more monitors
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/**
 * The monitors page: every monitor grouped by state, with its target, last
 * check and interval.
 *
 * @returns The page.
 */
export function MonitorListPage() {
  return (
    <section className="wl-page" data-testid="page-monitors">
      <PageHeader
        title="Monitors"
        description="Every endpoint Watchlamp checks, and how it answered last."
      />
      <MonitorList />
    </section>
  );
}
