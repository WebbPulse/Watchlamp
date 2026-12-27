import { useEffect } from 'react';
import { useLoadState, usePolledQuery } from '@webbpulse/api-client/react';
import { LoadError, SkeletonRows } from '@webbpulse/ui';
import { StatusView } from './StatusView';
import { STATUS_POLL_INTERVAL_MS, STATUS_QUERY_KEY } from './query';
import { fetchStatusDocument, type StatusDocument } from './status';

/** Props for {@link App}. */
export interface AppProps {
  /** Loads the status document, honouring the abort signal; the real fetch by default. */
  readonly load?: (signal: AbortSignal) => Promise<StatusDocument>;
}

/**
 * A status document is never empty: a page with no components still has an
 * overall status to show.
 *
 * @returns Always false.
 */
function neverEmpty(): boolean {
  return false;
}

/**
 * The Watchlamp status page: reads the page's `status.json` through the shared
 * polled query, re-reading it while the page stays open, and renders it.
 *
 * @param props - The component's props.
 * @returns The page's root element.
 */
export function App({ load = fetchStatusDocument }: AppProps) {
  const query = usePolledQuery<StatusDocument>(({ signal }) => load(signal), {
    queryKey: STATUS_QUERY_KEY,
    intervalMs: STATUS_POLL_INTERVAL_MS,
  });
  const state = useLoadState(query, { isEmpty: neverEmpty });
  const title = query.data?.page.title;

  useEffect(() => {
    if (title !== undefined) {
      window.document.title = title;
    }
  }, [title]);

  return (
    <main data-testid="page-status">
      <h1>System status</h1>
      {state.status === 'loading' && (
        <SkeletonRows count={3} label="Loading status" />
      )}
      {state.status === 'error' && (
        <LoadError message="This status page could not be loaded. Try again shortly." />
      )}
      {state.status === 'ready' && <StatusView document={state.data} />}
    </main>
  );
}
