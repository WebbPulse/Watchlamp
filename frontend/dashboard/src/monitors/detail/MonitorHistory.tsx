import {
  usePolledQuery,
  type PolledQueryResult,
} from '@webbpulse/api-client/react';
import { useId, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import type { Monitor } from '../../api/schemas';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { CheckFacts } from '../checks/CheckFacts';
import type { CheckResult, DailyUptime } from '../checks/schemas';
import { checkKey } from '../checks/words';
import { hasBeenChecked } from '../display';
import { monitorChecksPath } from '../paths';
import './detail.css';
import { ResponseChart } from './ResponseChart';
import { UptimeBar } from './UptimeBar';
import {
  describeFailures,
  formatUptime,
  totalsOver,
  UPTIME_WINDOWS,
} from './uptime';

/** How many of the latest checks the detail page lists. */
export const RECENT_CHECKS = 20;

/** How often the latest checks are read again, in milliseconds. */
const RECENT_POLL_MS = 30_000;

/** How often the daily figures are read again, in milliseconds. */
const UPTIME_POLL_MS = 60_000;

/** Props for {@link HistoryCard}. */
interface HistoryCardProps {
  /** The card's title. */
  readonly title: string;
  /** What the card holds. */
  readonly children: ReactNode;
}

/**
 * One titled card of the history column.
 *
 * @param props - The title and the content.
 * @returns The card.
 */
function HistoryCard({ title, children }: HistoryCardProps) {
  const titleId = useId();
  return (
    <section className="wl-card wl-detail-card" aria-labelledby={titleId}>
      <h2 id={titleId} className="wl-section-title">
        {title}
      </h2>
      {children}
    </section>
  );
}

/** Props for {@link QueryContent}. */
interface QueryContentProps<T> {
  /** The read. */
  readonly query: PolledQueryResult<T>;
  /** What is being read, as in `Loading uptime`. */
  readonly subject: string;
  /** Draws what was read. */
  readonly children: (data: T) => ReactNode;
}

/**
 * Draws a read's data, or its loading or error state before any arrives.
 *
 * @param props - The read, its subject and how to draw it.
 * @returns The content.
 */
function QueryContent<T>({ query, subject, children }: QueryContentProps<T>) {
  if (query.data !== null) {
    return children(query.data);
  }
  if (query.error !== null && query.error !== undefined) {
    return (
      <ErrorState
        error={query.error}
        fallback={`The ${subject} could not be loaded.`}
        onRetry={() => void query.refetch()}
      />
    );
  }
  return <LoadingState label={`Loading ${subject}`} rows={3} />;
}

/** Props for {@link UptimeFigures}. */
interface UptimeFiguresProps {
  /** Every day, oldest first. */
  readonly days: readonly DailyUptime[];
}

/**
 * The uptime percentage over each span of days, with the failures behind it.
 *
 * @param props - The days.
 * @returns The figures.
 */
function UptimeFigures({ days }: UptimeFiguresProps) {
  return (
    <dl className="wl-uptime-figures wl-num">
      {UPTIME_WINDOWS.map(({ label, days: count }) => {
        const totals = totalsOver(days, count);
        return (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{formatUptime(totals.uptime)}</dd>
            <dd>{describeFailures(totals)}</dd>
          </div>
        );
      })}
    </dl>
  );
}

/** Props for {@link RecentChecks}. */
interface RecentChecksProps {
  /** The latest checks, newest first. */
  readonly checks: readonly CheckResult[];
}

/**
 * The latest checks, one per line.
 *
 * @param props - The checks.
 * @returns The list, or a sentence when none is stored.
 */
function RecentChecks({ checks }: RecentChecksProps) {
  if (checks.length === 0) {
    return <p className="wl-history-note">No checks in the last 30 days.</p>;
  }
  return (
    <ul className="wl-check-list">
      {checks.map((check) => (
        <li key={checkKey(check)}>
          <CheckFacts check={check} />
        </li>
      ))}
    </ul>
  );
}

/** Props for {@link StoredHistory} and {@link MonitorHistory}. */
interface MonitorHistoryProps {
  /** The monitor. */
  readonly monitor: Monitor;
}

/**
 * Reads and draws the history of a monitor that has been checked.
 *
 * @param props - The monitor.
 * @returns The uptime, response time and recent check cards.
 */
function StoredHistory({ monitor }: MonitorHistoryProps) {
  const { checks, source } = useWatchlampApi();
  const monitorId = monitor.monitor_id;
  const uptime = usePolledQuery(
    ({ signal }) => checks.uptime(monitorId, { signal }),
    {
      queryKey: ['monitor-uptime', source, monitorId],
      intervalMs: UPTIME_POLL_MS,
    }
  );
  const recent = usePolledQuery(
    ({ signal }) =>
      checks.list(monitorId, {
        limit: RECENT_CHECKS,
        includeTotal: false,
        signal,
      }),
    {
      queryKey: ['monitor-recent-checks', source, monitorId],
      intervalMs: RECENT_POLL_MS,
    }
  );
  return (
    <>
      <HistoryCard title="Uptime">
        <QueryContent query={uptime} subject="uptime">
          {({ days }) => (
            <>
              <UptimeFigures days={days} />
              <UptimeBar days={days} />
              <p className="wl-history-note">
                Days start at midnight UTC. Checks during maintenance are not
                counted.
              </p>
            </>
          )}
        </QueryContent>
      </HistoryCard>
      <HistoryCard title="Response time">
        <QueryContent query={uptime} subject="response times">
          {({ days }) => <ResponseChart days={days} />}
        </QueryContent>
      </HistoryCard>
      <HistoryCard title="Recent checks">
        <QueryContent query={recent} subject="recent checks">
          {({ items }) => <RecentChecks checks={items} />}
        </QueryContent>
        <Link to={monitorChecksPath(monitorId)}>All checks</Link>
      </HistoryCard>
    </>
  );
}

/**
 * A monitor's uptime, response times and latest checks. One never checked has
 * none, so nothing is read for it.
 *
 * @param props - The monitor.
 * @returns The history column.
 */
export function MonitorHistory({ monitor }: MonitorHistoryProps) {
  return (
    <div className="wl-history" data-testid="monitor-history">
      {hasBeenChecked(monitor) ? (
        <StoredHistory monitor={monitor} />
      ) : (
        <HistoryCard title="Uptime and checks">
          <EmptyMessage
            title="No check history yet"
            message="Uptime, response times and checks will show here after the first check."
          />
        </HistoryCard>
      )}
    </div>
  );
}
