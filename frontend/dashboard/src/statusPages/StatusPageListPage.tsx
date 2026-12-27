import { RelativeTime } from '@webbpulse/app-shell/time';
import { Button } from '@webbpulse/ui';
import { Link } from 'react-router-dom';

import { useWatchlampApi } from '../api/context';
import type { StatusPage } from '../api/schemas';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import { describeComponentCount, describePageCount } from './display';
import { statusPagePath } from './paths';
import { useStatusPages } from './useStatusPages';

/** Props for {@link StatusPageRow}. */
interface StatusPageRowProps {
  /** The status page the row is for. */
  readonly page: StatusPage;
}

/**
 * One status page in the list.
 *
 * @param props - The status page.
 * @returns The row.
 */
function StatusPageRow({ page }: StatusPageRowProps) {
  return (
    <li className="wl-status-page">
      <div className="wl-monitor-text">
        <Link
          to={statusPagePath(page.page_id)}
          className="wl-monitor-name wl-break"
        >
          {page.title}
        </Link>
        <span className="wl-mono wl-monitor-target">
          {page.custom_domain ?? page.slug}
        </span>
      </div>
      <div className="wl-monitor-facts">
        <span>{describeComponentCount(page.components.length)}</span>
        <span>
          Changed <RelativeTime value={page.updated_at} />
        </span>
      </div>
    </li>
  );
}

/**
 * The list body: loading, error, empty, or the rows with their pager.
 *
 * @returns The list.
 */
function StatusPageList() {
  const list = useStatusPages(useWatchlampApi());
  const { pages } = list;

  if (pages === null) {
    if (list.error !== null) {
      return (
        <ErrorState
          error={list.error}
          fallback="The status pages could not be loaded."
          onRetry={list.refetch}
        />
      );
    }
    return <LoadingState label="Loading status pages" rows={3} />;
  }

  if (pages.length === 0) {
    return (
      <EmptyMessage
        title="No status pages yet"
        message="Status pages you create will be listed here."
      />
    );
  }

  return (
    <div className="wl-list">
      <p
        className="wl-list-count"
        data-testid="status-page-count"
        aria-live="polite"
      >
        {describePageCount(pages.length, list.hasMore, list.total)}
      </p>
      <ul className="wl-group-list" aria-label="Status pages">
        {pages.map((page) => (
          <StatusPageRow key={page.page_id} page={page} />
        ))}
      </ul>
      {list.error !== null ? (
        <ErrorState
          error={list.error}
          fallback="The next status pages could not be loaded."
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
            Load more status pages
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/**
 * The status pages screen: every page the org publishes.
 *
 * @returns The screen.
 */
export function StatusPageListPage() {
  return (
    <section className="wl-page" data-testid="page-status-pages">
      <PageHeader
        title="Status pages"
        description="The public pages that show your visitors what is up."
      />
      <StatusPageList />
    </section>
  );
}
