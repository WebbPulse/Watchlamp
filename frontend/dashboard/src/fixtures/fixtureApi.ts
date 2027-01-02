/**
 * The fixture data source for local development and end to end tests. It is
 * loaded only when the build sets `VITE_DATA_SOURCE=fixture`, and the frame
 * marks every page it feeds as fixture data. Its monitors are shaped exactly
 * like the API's, and it offers nothing the API does not.
 */

import {
  MONITOR_PAGE_SIZE,
  type MonitorListFilter,
  type MonitorListOptions,
  type ReadOptions,
  type WatchlampApi,
} from '../api/client';
import { createFixtureAlertsApi } from '../alerts/fixtureAlerts';
import { monitorSchema, type Monitor, type MonitorPage } from '../api/schemas';
import { createFixtureStatusPages } from './fixtureStatusPages';
import { createFixtureChecks } from './fixtureChecks';
import { createFixtureMaintenance } from './fixtureMaintenance';
import { createFixtureMonitorChanges } from './fixtureMonitorChanges';
import { fixtureError, settle } from './answers';

/** Which canned situation the fixture source plays. */
export type FixtureScenario = 'default' | 'quiet' | 'empty' | 'error';

/** The query parameter that picks a scenario, as in `/?fixture=empty`. */
export const FIXTURE_SCENARIO_PARAM = 'fixture';

/** What {@link createFixtureApi} plays. */
export interface FixtureApiOptions {
  /** The canned situation. Defaults to `default`. */
  readonly scenario?: FixtureScenario;
  /** How long each call waits before answering, in milliseconds. */
  readonly delayMs?: number;
}

/** One hand-written fixture monitor, before the shared defaults are applied. */
interface FixtureSeed {
  readonly id: string;
  readonly name: string;
  readonly url: string;
  readonly state: Monitor['state'];
  readonly interval: Monitor['interval_s'];
  readonly method?: Monitor['check']['method'];
  readonly paused?: boolean;
  readonly failures?: number;
  readonly assertion?: Monitor['check']['assertion'];
  readonly maxLatencyMs?: number;
  readonly responseMs?: number;
}

const SEEDS: readonly FixtureSeed[] = [
  {
    id: 'mon_checkout_api',
    name: 'Checkout API',
    url: 'https://api.example.com/v2/checkout/health',
    state: 'up',
    interval: 30,
    assertion: { kind: 'json_path', path: '$.status', equals: 'ok' },
    maxLatencyMs: 800,
  },
  {
    id: 'mon_marketing_site',
    name: 'Marketing site',
    url: 'https://www.example.com/',
    state: 'up',
    interval: 60,
    assertion: {
      kind: 'keyword',
      keyword: 'Start your trial',
      match: 'contains',
    },
  },
  {
    id: 'mon_payments_webhook',
    name: 'Payments webhook receiver',
    url: 'https://hooks.example.com/payments',
    method: 'POST',
    state: 'down',
    interval: 30,
    failures: 7,
    responseMs: 10_000,
  },
  {
    id: 'mon_search',
    name: 'Search',
    url: 'https://search.example.com/api/query?q=ping',
    state: 'degraded',
    interval: 60,
    failures: 2,
    maxLatencyMs: 400,
    responseMs: 1_240,
  },
  {
    id: 'mon_new_region',
    name: 'EU edge (new)',
    url: 'https://eu.edge.example.com/ping',
    state: 'pending',
    interval: 60,
  },
  {
    id: 'mon_legacy_admin',
    name: 'Legacy admin',
    url: 'https://admin-old.example.com/login',
    state: 'paused',
    interval: 300,
    paused: true,
  },
  {
    id: 'mon_docs',
    name: 'Docs',
    url: 'https://docs.example.com/',
    state: 'up',
    interval: 300,
  },
  {
    id: 'mon_auth',
    name: 'Auth service',
    url: 'https://auth.example.com/.well-known/openid-configuration',
    state: 'up',
    interval: 30,
    assertion: { kind: 'keyword', keyword: 'issuer', match: 'contains' },
  },
];

const FILLER_SERVICES = [
  'Inventory',
  'Billing',
  'Notifications',
  'Media CDN',
  'Reports',
  'GraphQL gateway',
  'Status feed',
  'Mobile config',
] as const;

const FILLER_STATES: readonly Monitor['state'][] = [
  'up',
  'up',
  'up',
  'degraded',
  'up',
  'pending',
  'up',
  'down',
];

const FILLER_INTERVALS: readonly Monitor['interval_s'][] = [30, 60, 180, 300];

/** What a monitor stores about its latest check. */
type LastCheck = Pick<
  Monitor,
  'last_checked_at' | 'last_outcome' | 'last_response_ms'
>;

/**
 * Builds a seed's latest check, a few minutes back so the relative time reads
 * the same on every run. A monitor waiting on its first check has none, and a
 * paused one keeps the check from before it was paused.
 *
 * @param seed - The hand-written fields.
 * @param index - The seed's position, used to vary the times.
 * @returns The latest check's fields.
 */
function lastCheckFromSeed(seed: FixtureSeed, index: number): LastCheck {
  if (seed.state === 'pending') {
    return {
      last_checked_at: null,
      last_outcome: null,
      last_response_ms: null,
    };
  }
  const minutesAgo = seed.state === 'paused' ? 3 * 24 * 60 : 1 + (index % 4);
  return {
    last_checked_at: new Date(
      Date.now() - minutesAgo * 60_000 - 5_000
    ).toISOString(),
    last_outcome: seed.state === 'paused' ? 'up' : seed.state,
    last_response_ms: seed.responseMs ?? 120 + ((index * 37) % 240),
  };
}

/**
 * Builds one stored monitor from a seed, through the same schema the live
 * client parses with, so a fixture can never hold a shape the API cannot.
 *
 * @param seed - The hand-written fields.
 * @param index - The seed's position, used to stagger timestamps.
 * @returns The monitor.
 */
function monitorFromSeed(seed: FixtureSeed, index: number): Monitor {
  const created = Date.UTC(2026, 10, 2, 9, 0) + index * 3_600_000;
  return monitorSchema.parse({
    monitor_id: seed.id,
    org_id: 'org_fixture',
    name: seed.name,
    type: 'http',
    check: {
      method: seed.method ?? 'GET',
      url: seed.url,
      headers:
        seed.method === 'POST' ? { Authorization: '********' } : undefined,
      body: seed.method === 'POST' ? '{"ping":true}' : null,
      timeout_ms: 10_000,
      expected_status: [{ low: 200, high: 299 }, 304],
      assertion: seed.assertion ?? null,
      follow_redirects: seed.method !== 'POST',
      max_latency_ms: seed.maxLatencyMs ?? null,
    },
    interval_s: seed.interval,
    threshold: 3,
    state: seed.state,
    consecutive_failures: seed.failures ?? 0,
    shard_id: seed.state === 'pending' ? null : `shard-${String(index % 4)}`,
    paused: seed.paused ?? false,
    version: 1 + (index % 3),
    created_at: new Date(created).toISOString(),
    updated_at: new Date(created + 86_400_000 * 3).toISOString(),
    ...lastCheckFromSeed(seed, index),
  });
}

/** Where the API lists each state; paused and waiting monitors share a place. */
const STATE_RANKS: Readonly<Record<Monitor['state'], number>> = {
  down: 0,
  degraded: 1,
  up: 2,
  paused: 3,
  pending: 3,
};

/**
 * Orders two monitors as the API lists them: by state, then by name without
 * case, then by id.
 *
 * @param a - One monitor.
 * @param b - The other.
 * @returns Negative when `a` comes first, positive when `b` does.
 */
function compareInListOrder(a: Monitor, b: Monitor): number {
  const rank = STATE_RANKS[a.state] - STATE_RANKS[b.state];
  if (rank !== 0) {
    return rank;
  }
  const name = a.name.toLowerCase().localeCompare(b.name.toLowerCase(), 'en');
  return name !== 0 ? name : a.monitor_id.localeCompare(b.monitor_id, 'en');
}

/**
 * Builds the default scenario's monitors: the hand-written seeds and enough
 * generated ones to need more than one page.
 *
 * @returns The monitors in list order.
 */
export function fixtureMonitors(): readonly Monitor[] {
  const filler: FixtureSeed[] = [];
  for (let index = 0; index < 34; index += 1) {
    const service = FILLER_SERVICES[index % FILLER_SERVICES.length]!;
    const region = ['us-west', 'us-east', 'eu-central', 'ap-south'][
      Math.floor(index / FILLER_SERVICES.length) % 4
    ]!;
    filler.push({
      id: `mon_${String(index).padStart(3, '0')}`,
      name: `${service} · ${region}`,
      url: `https://${region}.example.com/${service.toLowerCase().replace(/\s+/g, '-')}/health`,
      state: FILLER_STATES[index % FILLER_STATES.length]!,
      interval: FILLER_INTERVALS[index % FILLER_INTERVALS.length]!,
    });
  }
  return [...SEEDS, ...filler].map(monitorFromSeed).sort(compareInListOrder);
}

/** How many up monitors the quiet scenario holds: fewer than one page. */
const QUIET_UP_COUNT = 12;

/**
 * Builds the monitors a scenario plays. The quiet one holds a single page
 * with nothing down or degraded.
 *
 * @param scenario - The scenario.
 * @returns Its monitors in list order.
 */
function monitorsFor(scenario: FixtureScenario): readonly Monitor[] {
  if (scenario === 'default') {
    return fixtureMonitors();
  }
  if (scenario === 'quiet') {
    const monitors = fixtureMonitors();
    return [
      ...monitors
        .filter(({ state }) => state === 'up')
        .slice(0, QUIET_UP_COUNT),
      ...monitors.filter(
        ({ state }) => state === 'paused' || state === 'pending'
      ),
    ];
  }
  return [];
}

/**
 * Reports whether a filter keeps a monitor, matching as the API does.
 *
 * @param monitor - The monitor.
 * @param filter - The filter.
 * @returns True when the list holds it.
 */
function isListed(monitor: Monitor, filter: MonitorListFilter): boolean {
  const states = filter.states ?? [];
  const wanted = (filter.search ?? '').toLowerCase();
  return (
    (states.length === 0 || states.includes(monitor.state)) &&
    (monitor.name.toLowerCase().includes(wanted) ||
      monitor.check.url.toLowerCase().includes(wanted))
  );
}

/**
 * Builds the fixture data source.
 *
 * @param options - The scenario and the answer delay.
 * @returns A client shaped like the live one, marked `fixture`.
 */
export function createFixtureApi(
  options: FixtureApiOptions = {}
): WatchlampApi {
  const scenario = options.scenario ?? 'default';
  const delayMs = options.delayMs ?? 250;
  let monitors = monitorsFor(scenario);

  return {
    source: 'fixture',
    statusPages: createFixtureStatusPages({ scenario, delayMs }),
    maintenance: createFixtureMaintenance({
      isEmpty: scenario === 'empty',
      refuse: (status, code, message, path) =>
        fixtureError({ status, code, message, path }),
      answer: async (path, signal) => {
        await settle(delayMs, signal);
        if (scenario === 'error') {
          throw fixtureError({
            status: 503,
            code: 'SERVICE_UNAVAILABLE',
            message: 'Maintenance is unavailable right now.',
            path,
          });
        }
      },
    }),
    alerts: createFixtureAlertsApi({ scenario, delayMs }),
    monitorChanges: createFixtureMonitorChanges({
      delayMs,
      isFailing: scenario === 'error',
      read: () => monitors,
      write: (next) => {
        monitors = [...next].sort(compareInListOrder);
      },
    }),
    checks: createFixtureChecks({
      read: () => monitors,
      answer: async (path, signal) => {
        await settle(delayMs, signal);
        if (scenario === 'error') {
          throw fixtureError({
            status: 503,
            code: 'SERVICE_UNAVAILABLE',
            message: 'Check history is unavailable right now.',
            path,
          });
        }
      },
    }),
    async listMonitors(list: MonitorListOptions = {}): Promise<MonitorPage> {
      await settle(delayMs, list.signal);
      if (scenario === 'error') {
        throw fixtureError({
          status: 503,
          code: 'SERVICE_UNAVAILABLE',
          message: 'Monitors are unavailable right now.',
          path: '/v1/monitors',
        });
      }
      const start = list.cursor === undefined ? 0 : Number(list.cursor);
      const limit = list.limit ?? MONITOR_PAGE_SIZE;
      const end = start + limit;
      const isFiltered = Boolean(list.states?.length) || Boolean(list.search);
      const listed = monitors.filter((monitor) => isListed(monitor, list));
      return {
        items: listed.slice(start, end),
        next_cursor: end < listed.length ? String(end) : null,
        ...(isFiltered && start === 0
          ? { total: listed.length, total_is_lower_bound: false }
          : {}),
      };
    },
    async getMonitor(
      monitorId: string,
      read: ReadOptions = {}
    ): Promise<Monitor> {
      await settle(delayMs, read.signal);
      const path = `/v1/monitors/${monitorId}`;
      if (scenario === 'error') {
        throw fixtureError({
          status: 503,
          code: 'SERVICE_UNAVAILABLE',
          message: 'This monitor is unavailable right now.',
          path,
        });
      }
      const monitor = monitors.find((item) => item.monitor_id === monitorId);
      if (monitor === undefined) {
        throw fixtureError({
          status: 404,
          code: 'NOT_FOUND',
          message: 'Monitor not found.',
          path,
        });
      }
      return monitor;
    },
  };
}

/**
 * Reads the scenario a URL asks for, falling back to `default`.
 *
 * @param search - The URL's query string, such as `?fixture=empty`.
 * @returns The scenario.
 */
export function fixtureScenarioFrom(search: string): FixtureScenario {
  const value = new URLSearchParams(search).get(FIXTURE_SCENARIO_PARAM);
  return value === 'quiet' || value === 'empty' || value === 'error'
    ? value
    : 'default';
}
