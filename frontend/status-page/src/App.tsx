import { useEffect, useState } from 'react';
import { useLoadState, usePolledQuery } from '@webbpulse/api-client/react';
import { LoadError, SkeletonRows } from '@webbpulse/ui';
import { formatAge } from './format';
import { StatusView } from './StatusView';
import { STATUS_POLL_INTERVAL_MS, STATUS_QUERY_KEY } from './query';
import {
  StatusPageNotFoundError,
  documentAge,
  fetchStatusDocument,
  isStale,
  type StatusDocument,
  type ThemeMode,
} from './status';

/** Props for {@link App}. */
export interface AppProps {
  /** Loads the status document, honouring the abort signal; the real fetch by default. */
  readonly load?: (signal: AbortSignal) => Promise<StatusDocument>;
  /** Reads the current time in epoch milliseconds; `Date.now` by default. */
  readonly now?: () => number;
}

/** How often the page re-reads the clock, so ages and staleness stay current. */
export const CLOCK_TICK_MS = 30_000;

/** The document title while the address has no status page. */
export const NOT_FOUND_TITLE = 'Status page not found';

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
 * Reads the clock now, again every {@link CLOCK_TICK_MS}, and again whenever
 * `revision` changes, so an age shown right after a read is current.
 *
 * @param now - Reads the current time in epoch milliseconds.
 * @param revision - Changes whenever what is on screen changes.
 * @returns The time at the latest reading.
 */
function useClock(now: () => number, revision: string): number {
  const [time, setTime] = useState(now);
  useEffect(() => {
    setTime(now());
    const timer = setInterval(() => {
      setTime(now());
    }, CLOCK_TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, [now, revision]);
  return time;
}

/**
 * Paints the page's theme as `data-theme` on `<html>` for `theme.css`, so the
 * whole page follows it. An `auto` page leaves the attribute off and follows
 * the visitor's system preference.
 *
 * @param mode - The page's theme mode.
 */
function paintTheme(mode: ThemeMode): void {
  const root = window.document.documentElement;
  if (mode === 'auto') {
    root.removeAttribute('data-theme');
  } else {
    root.setAttribute('data-theme', mode);
  }
}

/** Props for {@link Notices}. */
interface NoticesProps {
  /** The document on screen. */
  readonly document: StatusDocument;
  /** Whether the latest read failed while this document stayed on screen. */
  readonly failed: boolean;
  /** When the document on screen was last read, in epoch milliseconds. */
  readonly lastReadAt: number | null;
  /** Whether a read is in flight. */
  readonly retrying: boolean;
  /** Reads the document again now. */
  readonly onRetry: () => void;
  /** The current time, in epoch milliseconds. */
  readonly time: number;
}

/**
 * Describes how long ago the document on screen was last read.
 *
 * @param lastReadAt - When it was read, or null when unknown.
 * @param time - The current time.
 * @returns A sentence fragment such as `Last updated 4 minutes ago`.
 */
function lastUpdated(lastReadAt: number | null, time: number): string {
  return lastReadAt === null
    ? 'Showing the last status this page loaded'
    : `Last updated ${formatAge(Math.max(0, time - lastReadAt))}`;
}

/**
 * Describes how old the document's own render is.
 *
 * @param document - The document on screen.
 * @param time - The current time.
 * @returns The stale warning.
 */
function staleMessage(document: StatusDocument, time: number): string {
  const age = documentAge(document, time);
  return age === null
    ? 'This status may be out of date: the time it was published is unknown.'
    : `This status may be out of date: it was last published ${formatAge(age)}.`;
}

/**
 * The banners above a shown document: a failed refresh, kept data and the
 * retry, and a warning when the document itself is older than the renderer's
 * cadence allows.
 *
 * @param props - The component's props.
 * @returns The banners, or nothing when the document is current.
 */
function Notices({
  document,
  failed,
  lastReadAt,
  retrying,
  onRetry,
  time,
}: NoticesProps) {
  const stale = isStale(document, time);
  if (!failed && !stale) {
    return null;
  }
  return (
    <div className="notices">
      {failed && (
        <LoadError
          data-testid="refresh-failed"
          message={`Couldn't load the latest status. ${lastUpdated(lastReadAt, time)}; retrying.`}
          onRetry={onRetry}
          retrying={retrying}
        />
      )}
      {stale && (
        <p role="status" className="notice-stale" data-testid="stale-status">
          {staleMessage(document, time)}
        </p>
      )}
    </div>
  );
}

/**
 * The page shown when this address has no published status page.
 *
 * @returns The not-found body.
 */
function NotFound() {
  return (
    <>
      <h1>{NOT_FOUND_TITLE}</h1>
      <p data-testid="not-found">
        There is no status page at this address. Check the link you followed, or
        ask the service for its status page address.
      </p>
    </>
  );
}

/**
 * The Watchlamp status page: reads the page's `status.json` through the shared
 * polled query, re-reading it while the page stays open, and renders it. A
 * missing document shows a not-found page; a failed read keeps the last
 * document with a retrying banner, or shows a retrying error when there is
 * none; a document older than the renderer's cadence carries a stale warning.
 *
 * @param props - The component's props.
 * @returns The page's root element.
 */
export function App({ load = fetchStatusDocument, now = Date.now }: AppProps) {
  const query = usePolledQuery<StatusDocument>(({ signal }) => load(signal), {
    queryKey: STATUS_QUERY_KEY,
    intervalMs: STATUS_POLL_INTERVAL_MS,
  });
  const state = useLoadState(query, { isEmpty: neverEmpty });
  const time = useClock(
    now,
    `${String(query.lastUpdatedAt)}:${String(query.error !== null)}`
  );
  const notFound =
    state.status === 'error' && state.error instanceof StatusPageNotFoundError;
  const title = notFound ? NOT_FOUND_TITLE : query.data?.page.title;
  const mode = query.data?.page.theme.mode ?? 'auto';
  const retry = () => {
    void query.refetch();
  };

  useEffect(() => {
    if (title !== undefined) {
      window.document.title = title;
    }
  }, [title]);

  useEffect(() => {
    paintTheme(mode);
  }, [mode]);

  if (notFound) {
    return (
      <main data-testid="page-status">
        <NotFound />
      </main>
    );
  }

  return (
    <main data-testid="page-status">
      <h1>System status</h1>
      {state.status === 'loading' && (
        <SkeletonRows count={3} label="Loading status" />
      )}
      {state.status === 'error' && (
        <LoadError
          message="This status page could not be loaded. Retrying automatically."
          onRetry={retry}
          retrying={query.isFetching}
        />
      )}
      {state.status === 'ready' && (
        <>
          <Notices
            document={state.data}
            failed={query.error !== null}
            lastReadAt={query.lastUpdatedAt}
            retrying={query.isFetching}
            onRetry={retry}
            time={time}
          />
          <StatusView document={state.data} />
        </>
      )}
    </main>
  );
}
