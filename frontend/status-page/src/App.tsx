import { useEffect, useState } from 'react';
import { StatusView } from './StatusView';
import { fetchStatusDocument, type StatusDocument } from './status';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'failed' }
  | { kind: 'loaded'; document: StatusDocument };

/**
 * The Watchlamp status page: fetches the page's `status.json` and renders it.
 *
 * @param props - The component's props.
 * @param props.load - Loads the status document; the real fetch by default.
 * @returns The page's root element.
 */
export function App({
  load = fetchStatusDocument,
}: {
  load?: () => Promise<StatusDocument>;
}) {
  const [state, setState] = useState<LoadState>({ kind: 'loading' });

  useEffect(() => {
    let current = true;
    load().then(
      (document) => {
        if (current) {
          setState({ kind: 'loaded', document });
          window.document.title = document.page.title;
        }
      },
      () => {
        if (current) {
          setState({ kind: 'failed' });
        }
      }
    );
    return () => {
      current = false;
    };
  }, [load]);

  return (
    <main data-testid="page-status">
      <h1>System status</h1>
      {state.kind === 'loading' && <p role="status">Loading status…</p>}
      {state.kind === 'failed' && (
        <p role="alert">
          This status page could not be loaded. Try again shortly.
        </p>
      )}
      {state.kind === 'loaded' && <StatusView document={state.document} />}
    </main>
  );
}
