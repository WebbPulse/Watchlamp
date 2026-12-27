import { usePagedList } from '@webbpulse/api-client/react';
import { RelativeTime } from '@webbpulse/app-shell/time';
import { Button, Table, type TableColumn } from '@webbpulse/ui';
import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';

import type { WatchlampApi } from '../api/client';
import { useWatchlampApi } from '../api/context';
import type { Monitor } from '../api/schemas';
import { PageHeader } from '../components/PageHeader';
import { RequireSession } from '../components/RequireSession';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import {
  describeCount,
  describeInterval,
  formatInterval,
  hasBeenChecked,
  lastCheckedAt,
  reportsLastCheck,
  type ListTotal,
} from './display';
import { StateBadge } from './StateBadge';

/** The monitor list's columns, apart from the last check. */
const BASE_COLUMNS: readonly TableColumn<Monitor>[] = [
  {
    key: 'state',
    className: 'wl-col-state',
    header: 'State',
    width: '8.5rem',
    cell: (monitor) => <StateBadge monitor={monitor} />,
  },
  {
    key: 'monitor',
    className: 'wl-col-monitor',
    header: 'Monitor',
    cell: (monitor) => (
      <div className="wl-monitor-cell">
        <Link
          className="wl-monitor-name"
          to={`/monitors/${encodeURIComponent(monitor.monitor_id)}`}
        >
          {monitor.name}
        </Link>
        <span className="wl-monitor-target wl-mono" title={monitor.check.url}>
          <span className="wl-method">{monitor.check.method}</span>{' '}
          {monitor.check.url}
        </span>
      </div>
    ),
  },
  {
    key: 'interval',
    className: 'wl-col-interval',
    header: 'Interval',
    align: 'end',
    width: '6rem',
    cell: (monitor) => (
      <span
        className="wl-num"
        aria-label={describeInterval(monitor.interval_s)}
      >
        {formatInterval(monitor.interval_s)}
      </span>
    ),
  },
];

/** The last-check column, drawn only once the API reports check times. */
const LAST_CHECK_COLUMN: TableColumn<Monitor> = {
  key: 'last-check',
  className: 'wl-col-last-check',
  header: 'Last check',
  width: '9rem',
  cell: (monitor) => {
    const checkedAt = lastCheckedAt(monitor);
    if (checkedAt !== null) {
      return <RelativeTime value={checkedAt} className="wl-num" />;
    }
    return (
      <span className="wl-quiet">
        {hasBeenChecked(monitor) ? 'Not reported' : 'No checks yet'}
      </span>
    );
  },
};

/**
 * The columns for the monitors shown: the last-check column joins only when
 * one of them carries a check time.
 *
 * @param monitors - The monitors shown.
 * @returns The columns, in order.
 */
function columnsFor(
  monitors: readonly Monitor[]
): readonly TableColumn<Monitor>[] {
  if (!reportsLastCheck(monitors)) {
    return BASE_COLUMNS;
  }
  return [
    ...BASE_COLUMNS.slice(0, 2),
    LAST_CHECK_COLUMN,
    ...BASE_COLUMNS.slice(2),
  ];
}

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
 * The list body: loading, error, empty, or the table with its pager.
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
      <div className="wl-card wl-table-card">
        <Table
          columns={columnsFor(list.items)}
          rows={list.items}
          rowKey={(monitor) => monitor.monitor_id}
          label="Monitors"
          density="compact"
          className="wl-table"
        />
      </div>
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
 * The monitors page: every monitor with its target, state, last check and
 * interval.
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
      <RequireSession subject="monitors">
        <MonitorList />
      </RequireSession>
    </section>
  );
}
