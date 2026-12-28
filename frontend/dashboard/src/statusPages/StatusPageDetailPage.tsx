import { ApiError } from '@webbpulse/api-client';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { Link, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../api/context';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import { ComponentEditor } from './components/ComponentEditor';
import { CustomDomainPanel } from './domain/CustomDomainPanel';
import { STATUS_PAGES_PATH } from './paths';
import { statusPageKey } from './queryKeys';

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
    { queryKey: statusPageKey(api.source, pageId) }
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
      <ComponentEditor page={page} />
      <CustomDomainPanel
        page={page}
        checkFailed={query.error !== null && query.error !== undefined}
        onCheck={query.refetch}
      />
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
