import { ApiError } from '@webbpulse/api-client';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { Link, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../api/context';
import type { PageComponent } from '../api/schemas';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import { STATUS_PAGES_PATH } from './paths';

/** Props for {@link PageComponents}. */
interface PageComponentsProps {
  /** The components the page shows, in order. */
  readonly components: readonly PageComponent[];
}

/**
 * The components a status page shows, in page order.
 *
 * @param props - The components.
 * @returns The components card.
 */
function PageComponents({ components }: PageComponentsProps) {
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="page-components"
    >
      <h2 id="page-components" className="wl-section-title">
        Components
      </h2>
      {components.length === 0 ? (
        <p className="wl-page-description">
          This page shows no components yet.
        </p>
      ) : (
        <ul className="wl-group-list" aria-labelledby="page-components">
          {components.map((component) => (
            <li key={component.monitor_id} className="wl-status-page">
              <span className="wl-break">{component.name}</span>
              {component.group === null ? null : (
                <span className="wl-monitor-facts">{component.group}</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Props for {@link StatusPageDetail}. */
interface StatusPageDetailProps {
  /** The status page's ID, from the route. */
  readonly pageId: string;
}

/**
 * Reads one status page and shows what it is made of.
 *
 * @param props - The status page's ID.
 * @returns The page's details, or its loading, missing or error state.
 */
function StatusPageDetail({ pageId }: StatusPageDetailProps) {
  const api = useWatchlampApi();
  const query = usePolledQuery(
    ({ signal }) => api.statusPages.get(pageId, { signal }),
    { queryKey: ['status-page', api.source, pageId] }
  );

  if (query.data === null) {
    if (query.error instanceof ApiError && query.error.status === 404) {
      return (
        <EmptyMessage
          title="Status page not found"
          message="It may have been deleted, or the link may be wrong."
          action={<Link to={STATUS_PAGES_PATH}>All status pages</Link>}
        />
      );
    }
    if (query.error !== null && query.error !== undefined) {
      return (
        <ErrorState
          error={query.error}
          fallback="This status page could not be loaded."
          onRetry={() => void query.refetch()}
        />
      );
    }
    return <LoadingState label="Loading status page" rows={4} />;
  }

  const page = query.data;
  return (
    <>
      <PageHeader
        eyebrow={<Link to={STATUS_PAGES_PATH}>Status pages</Link>}
        title={page.title}
        description={
          <span className="wl-mono wl-break">
            {page.custom_domain ?? page.slug}
          </span>
        }
      />
      <PageComponents components={page.components} />
    </>
  );
}

/**
 * The status page detail screen.
 *
 * @returns The screen.
 */
export function StatusPageDetailPage() {
  const { pageId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-status-page-detail">
      <StatusPageDetail key={pageId} pageId={pageId} />
    </section>
  );
}
