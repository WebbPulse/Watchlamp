/**
 * The stored checks and daily uptime of the fixture data source, worked out
 * from each monitor's own state so the pages agree with one another.
 */

import type { Monitor } from '../api/schemas';
import type { CheckListOptions, ChecksApi } from '../monitors/checks/api';
import { UPTIME_DAYS } from '../monitors/checks/api';
import type { CheckResult, DailyUptime } from '../monitors/checks/schemas';
import { fixtureError } from './answers';

/** The region scheduled checks run from. */
const PRIMARY_REGION = 'us-west-2';

/** The region that confirms a failed check. */
const CONFIRMING_REGION = 'us-east-1';

/** How many scheduled checks a fixture monitor keeps: over two full pages. */
const SCHEDULED_CHECKS = 130;

/** How many days back a fixture monitor was first checked. */
const DAYS_OF_HISTORY = 62;

const DAY_MS = 86_400_000;

/** What {@link createFixtureChecks} shares with the rest of the fixture source. */
export interface FixtureChecksOptions {
  /** Reads the monitors the source holds. */
  readonly read: () => readonly Monitor[];
  /** Waits out the answer delay, or fails the call. */
  readonly answer: (path: string, signal?: AbortSignal) => Promise<void>;
}

/**
 * Decides what one scheduled check found. The latest checks match the
 * monitor's state; an outage and a slow spell sit further back.
 *
 * @param monitor - The monitor.
 * @param index - The check's place, 0 for the latest.
 * @returns The outcome.
 */
function outcomeAt(monitor: Monitor, index: number): CheckResult['outcome'] {
  if (index < Math.max(monitor.consecutive_failures, 1)) {
    return monitor.last_outcome ?? 'up';
  }
  if (index >= 70 && index < 74) {
    return 'down';
  }
  return index % 23 === 11 ? 'degraded' : 'up';
}

/**
 * Builds one stored check.
 *
 * @param monitor - The monitor.
 * @param index - The check's place, 0 for the latest.
 * @param role - Whether it is the scheduled check or its confirmation.
 * @returns The check.
 */
function checkAt(
  monitor: Monitor,
  index: number,
  role: CheckResult['role']
): CheckResult {
  const outcome = outcomeAt(monitor, index);
  const timedOut = outcome === 'down' && index % 2 === 0;
  const base = monitor.last_response_ms ?? 180;
  const latency = timedOut
    ? monitor.check.timeout_ms
    : index === 0
      ? base
      : 110 + ((index * 53) % 170) + (outcome === 'degraded' ? 900 : 0);
  const latest = Date.parse(monitor.last_checked_at ?? '');
  const checkedAt =
    latest -
    index * monitor.interval_s * 1000 +
    (role === 'confirmation' ? 2_000 : 0);
  return {
    checked_at: new Date(checkedAt).toISOString(),
    region: role === 'primary' ? PRIMARY_REGION : CONFIRMING_REGION,
    role,
    outcome,
    status_code: timedOut ? null : outcome === 'down' ? 503 : 200,
    latency_ms: latency,
    timings: {
      dns_ms: 4,
      connect_ms: 18,
      tls_ms: 31,
      ttfb_ms: timedOut ? null : latency - 12,
    },
    error_kind:
      outcome === 'down' ? (timedOut ? 'timeout' : 'status_mismatch') : null,
    in_maintenance: index >= 96 && index < 100,
  };
}

/**
 * Builds a monitor's stored checks, newest first. Each failed check is
 * followed by its confirmation from the second region.
 *
 * @param monitor - The monitor.
 * @returns The checks, none for a monitor never checked.
 */
function checksOf(monitor: Monitor): readonly CheckResult[] {
  if ((monitor.last_checked_at ?? null) === null) {
    return [];
  }
  return Array.from({ length: SCHEDULED_CHECKS }, (_, index) => {
    const primary = checkAt(monitor, index, 'primary');
    return primary.outcome === 'down'
      ? [checkAt(monitor, index, 'confirmation'), primary]
      : [primary];
  }).flat();
}

/**
 * Builds one day of a monitor's uptime. The days before the first check and
 * two days it was paused hold no checks.
 *
 * @param monitor - The monitor.
 * @param ago - How many days back, 0 for today.
 * @returns The day.
 */
function dayOf(monitor: Monitor, ago: number): DailyUptime {
  const day = new Date(Date.now() - ago * DAY_MS).toISOString().slice(0, 10);
  const wasPaused = ago === 33 || ago === 34;
  if (
    ago >= DAYS_OF_HISTORY ||
    wasPaused ||
    (monitor.last_checked_at ?? null) === null
  ) {
    return {
      day,
      partial: ago === 0,
      checks: 0,
      failures: 0,
      uptime: null,
      response_samples: 0,
      response_p50_ms: null,
      response_p95_ms: null,
    };
  }
  const wholeDay = 86_400 / monitor.interval_s;
  const checks = ago === 0 ? Math.floor(wholeDay / 3) : wholeDay;
  const failures =
    ago === 0
      ? monitor.consecutive_failures
      : ago === 19
        ? Math.floor(checks * 0.4)
        : ago === 47
          ? checks
          : ago % 13 === 5
            ? 2
            : 0;
  const median = 150 + ((ago * 29) % 60) + (ago === 19 ? 220 : 0);
  const answered = failures < checks;
  return {
    day,
    partial: ago === 0,
    checks,
    failures,
    uptime: Math.floor(((checks - failures) * 10_000) / checks) / 100,
    response_samples: checks - failures,
    response_p50_ms: answered ? median : null,
    response_p95_ms: answered ? median * 2 + ((ago * 41) % 90) : null,
  };
}

/**
 * Answers one page the way the API does: it reads `limit` checks and then
 * filters them, so a filtered page may be short or empty with more to come.
 *
 * @param checks - Every stored check, newest first.
 * @param options - The filter and the page.
 * @returns The page.
 */
function pageOf(checks: readonly CheckResult[], options: CheckListOptions) {
  const matches = (check: CheckResult) =>
    (options.outcome === undefined || check.outcome === options.outcome) &&
    (options.region === undefined || check.region === options.region);
  const start = Number(options.cursor ?? 0);
  const end = start + (options.limit ?? 50);
  const counts = options.cursor === undefined && options.includeTotal !== false;
  return {
    items: checks.slice(start, end).filter(matches),
    next_cursor: end < checks.length ? String(end) : null,
    total: counts ? checks.filter(matches).length : null,
    total_is_lower_bound: false,
  };
}

/**
 * Builds the fixture client of stored checks and uptime.
 *
 * @param options - The monitors and the shared delay.
 * @returns The client.
 */
export function createFixtureChecks({
  read,
  answer,
}: FixtureChecksOptions): ChecksApi {
  /**
   * Waits, then finds a monitor or refuses with 404.
   *
   * @param monitorId - The monitor's id.
   * @param path - The path being read.
   * @param signal - Aborts the wait.
   * @returns The monitor.
   */
  const find = async (
    monitorId: string,
    path: string,
    signal?: AbortSignal
  ): Promise<Monitor> => {
    await answer(path, signal);
    const monitor = read().find((item) => item.monitor_id === monitorId);
    if (monitor === undefined) {
      throw fixtureError({
        status: 404,
        code: 'NOT_FOUND',
        message: 'Monitor not found.',
        path,
      });
    }
    return monitor;
  };
  return {
    async list(monitorId, options = {}) {
      const path = `/v1/monitors/${monitorId}/results`;
      const monitor = await find(monitorId, path, options.signal);
      return pageOf(checksOf(monitor), options);
    },
    async uptime(monitorId, { signal } = {}) {
      const path = `/v1/monitors/${monitorId}/uptime`;
      const monitor = await find(monitorId, path, signal);
      return {
        days: Array.from({ length: UPTIME_DAYS }, (_, index) =>
          dayOf(monitor, UPTIME_DAYS - 1 - index)
        ),
      };
    },
  };
}
