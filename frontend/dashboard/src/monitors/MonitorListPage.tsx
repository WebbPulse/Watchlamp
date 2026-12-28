import { Button } from '@webbpulse/ui';
import { useCallback, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useWatchlampApi } from '../api/context';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import { describeCount } from './display';
import { Filters } from './list/Filters';
import {
  filterKey,
  readFilter,
  withFilter,
  type MonitorFilter,
} from './list/filterState';
import { MonitorGroups } from './MonitorGroups';
import { NEW_MONITOR_PATH } from './paths';
import { useMonitorPages } from './useMonitorPages';

/** Props for {@link MonitorList}. */
interface MonitorListProps {
  /** What narrows the list. */
  readonly filter: MonitorFilter;
}

/**
 * The list body: loading, error, empty, or the groups with their pager.
 *
 * @param props - What narrows the list.
 * @returns The list.
 */
function MonitorList({ filter }: MonitorListProps) {
  const api = useWatchlampApi();
  const list = useMonitorPages(api, filter);
  const { monitors } = list;

  if (monitors === null) {
    if (list.error !== null) {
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

  if (monitors.length === 0) {
    return filterKey(filter) !== '' ? (
      <EmptyMessage
        title="No monitors match"
        message="Try another state or a different search."
      />
    ) : (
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
        {describeCount(monitors.length, list.hasMore, list.total)}
      </p>
      <MonitorGroups
        monitors={monitors}
        hasMore={list.hasMore}
        claim={list.claim}
      />
      {list.error !== null ? (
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
 * check and interval, narrowed by the filters in the page's address.
 *
 * @returns The page.
 */
export function MonitorListPage() {
  const [params, setParams] = useSearchParams();
  const filter = useMemo(() => readFilter(params), [params]);
  const changeFilter = useCallback(
    (change: Partial<MonitorFilter>) => {
      setParams((current) => withFilter(current, change), { replace: true });
    },
    [setParams]
  );
  return (
    <section className="wl-page" data-testid="page-monitors">
      <PageHeader
        title="Monitors"
        description="Every endpoint Watchlamp checks, and how it answered last."
        aside={
          <Button asChild>
            <Link to={NEW_MONITOR_PATH}>New monitor</Link>
          </Button>
        }
      />
      <Filters filter={filter} onChange={changeFilter} />
      <MonitorList key={filterKey(filter)} filter={filter} />
    </section>
  );
}
