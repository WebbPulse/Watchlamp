import { ApiError } from '@webbpulse/api-client';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { RelativeTime } from '@webbpulse/app-shell/time';
import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../api/context';
import type { Monitor } from '../api/schemas';
import { PageHeader } from '../components/PageHeader';
import { EmptyMessage, ErrorState, LoadingState } from '../components/states';
import {
  describeAssertion,
  describeHeaderNames,
  describeThreshold,
  formatExpectedStatus,
  formatMs,
} from './config';
import { describeInterval, hasBeenChecked } from './display';
import { StateBadge } from './StateBadge';

/** How often the detail page rereads the monitor, in milliseconds. */
const MONITOR_POLL_MS = 30_000;

/** Props for {@link ConfigRow}. */
interface ConfigRowProps {
  /** The setting's name. */
  readonly term: string;
  /** The setting's value. */
  readonly children: ReactNode;
}

/**
 * One setting in the configuration list.
 *
 * @param props - The name and value.
 * @returns The term and its description.
 */
function ConfigRow({ term, children }: ConfigRowProps) {
  return (
    <div className="wl-config-row">
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** Props for {@link MonitorConfig}. */
interface MonitorConfigProps {
  /** The monitor whose configuration is listed. */
  readonly monitor: Monitor;
}

/**
 * The monitor's check configuration, as the API stores it.
 *
 * @param props - The monitor.
 * @returns The configuration card.
 */
function MonitorConfig({ monitor }: MonitorConfigProps) {
  const { check } = monitor;
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="monitor-config"
    >
      <h2 id="monitor-config" className="wl-section-title">
        Check configuration
      </h2>
      <dl className="wl-config">
        <ConfigRow term="Request">
          <span className="wl-mono wl-break">
            <span className="wl-method">{check.method}</span> {check.url}
          </span>
        </ConfigRow>
        <ConfigRow term="Runs">
          {describeInterval(monitor.interval_s)}
        </ConfigRow>
        <ConfigRow term="Marked down">
          {describeThreshold(monitor.threshold)}
        </ConfigRow>
        <ConfigRow term="Expected status">
          <span className="wl-num">
            {formatExpectedStatus(check.expected_status)}
          </span>
        </ConfigRow>
        <ConfigRow term="Body assertion">
          {describeAssertion(check.assertion)}
        </ConfigRow>
        <ConfigRow term="Timeout">
          <span className="wl-num">{formatMs(check.timeout_ms)}</span>
        </ConfigRow>
        <ConfigRow term="Slow above">
          {check.max_latency_ms === null ? (
            'No limit'
          ) : (
            <span className="wl-num">{formatMs(check.max_latency_ms)}</span>
          )}
        </ConfigRow>
        <ConfigRow term="Redirects">
          {check.follow_redirects ? 'Followed' : 'Not followed'}
        </ConfigRow>
        <ConfigRow term="Headers sent">
          {describeHeaderNames(check.headers)}
        </ConfigRow>
        <ConfigRow term="Failed checks in a row">
          <span className="wl-num">{monitor.consecutive_failures}</span>
        </ConfigRow>
        <ConfigRow term="Created">
          <RelativeTime value={monitor.created_at} />
        </ConfigRow>
        <ConfigRow term="Last changed">
          <RelativeTime value={monitor.updated_at} />
        </ConfigRow>
      </dl>
    </section>
  );
}

/** Props for {@link MonitorHistory}. */
interface MonitorHistoryProps {
  /** The monitor whose history the section is for. */
  readonly monitor: Monitor;
}

/**
 * Where check history, uptime and the response-time chart will go. The API
 * serves none of them yet, so the section says the view is coming, or that
 * there is no history when the monitor has never been checked.
 *
 * @param props - The monitor.
 * @returns The history section.
 */
function MonitorHistory({ monitor }: MonitorHistoryProps) {
  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="monitor-history"
      data-testid="monitor-history"
    >
      <h2 id="monitor-history" className="wl-section-title">
        Recent checks and uptime
      </h2>
      <EmptyMessage
        title={hasBeenChecked(monitor) ? 'Coming soon' : 'No check history yet'}
        message="Recent checks, uptime and response times will show here."
      />
    </section>
  );
}

/**
 * Whether a read failed because the monitor does not exist.
 *
 * @param error - The read's error.
 * @returns True for a 404 from the API.
 */
function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/** Props for {@link MonitorDetail}. */
interface MonitorDetailProps {
  /** The monitor's ID, from the route. */
  readonly monitorId: string;
}

/**
 * Reads one monitor and shows its state, configuration and history.
 *
 * @param props - The monitor's ID.
 * @returns The monitor's details, or its loading, missing or error state.
 */
function MonitorDetail({ monitorId }: MonitorDetailProps) {
  const api = useWatchlampApi();
  const query = usePolledQuery(
    ({ signal }) => api.getMonitor(monitorId, { signal }),
    {
      queryKey: ['monitor', api.source, monitorId],
      intervalMs: MONITOR_POLL_MS,
    }
  );

  if (query.data === null) {
    if (isNotFound(query.error)) {
      return (
        <EmptyMessage
          title="Monitor not found"
          message="It may have been deleted, or the link may be wrong."
          action={<Link to="/monitors">All monitors</Link>}
        />
      );
    }
    if (query.error !== null && query.error !== undefined) {
      return (
        <ErrorState
          error={query.error}
          fallback="This monitor could not be loaded."
          onRetry={() => void query.refetch()}
        />
      );
    }
    return <LoadingState label="Loading monitor" rows={4} />;
  }

  const monitor = query.data;
  return (
    <>
      <PageHeader
        eyebrow={<Link to="/monitors">Monitors</Link>}
        title={monitor.name}
        description={
          <span className="wl-mono wl-break">{monitor.check.url}</span>
        }
        aside={<StateBadge monitor={monitor} />}
      />
      <div className="wl-detail-grid">
        <MonitorHistory monitor={monitor} />
        <MonitorConfig monitor={monitor} />
      </div>
    </>
  );
}

/**
 * The monitor detail screen: one monitor's state, configuration and, once
 * the API serves it, history.
 *
 * @returns The screen.
 */
export function MonitorDetailPage() {
  const { monitorId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-monitor-detail">
      <MonitorDetail monitorId={monitorId} />
    </section>
  );
}
