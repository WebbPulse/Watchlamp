/** The incidents the fixture data source holds. */

import {
  INCIDENT_PAGE_SIZE,
  type IncidentsApi,
  type IncidentState,
} from '../incidents/api';
import { incidentSchema, type Incident } from '../incidents/schemas';
import { fixtureError, settle } from './answers';
import type { FixtureApiOptions } from './fixtureApi';

/** One hand-written fixture incident, before the shared defaults are applied. */
interface IncidentSeed {
  readonly id: string;
  readonly title: string;
  readonly severity: Incident['severity'];
  readonly status: Incident['status'];
  readonly monitorId: string | null;
  readonly components: readonly string[];
  readonly startedAt: string;
  readonly resolvedAt?: string;
}

const OPEN_SEEDS: readonly IncidentSeed[] = [
  {
    id: 'inc_payments_webhook',
    title: 'Payments webhook receiver is down',
    severity: 'critical',
    status: 'investigating',
    monitorId: 'mon_payments_webhook',
    components: ['mon_payments_webhook'],
    startedAt: '2026-12-26T21:42:00Z',
  },
  {
    id: 'inc_search_slow',
    title: 'Search is answering slowly',
    severity: 'warning',
    status: 'identified',
    monitorId: 'mon_search',
    components: ['mon_search'],
    startedAt: '2026-12-26T18:05:00Z',
  },
  {
    id: 'inc_sign_in_errors',
    title: 'Some customers cannot sign in',
    severity: 'error',
    status: 'monitoring',
    monitorId: null,
    components: ['mon_auth', 'mon_checkout_api'],
    startedAt: '2026-12-26T09:30:00Z',
  },
];

/** How many resolved incidents the default scenario holds: more than a page. */
const RESOLVED_COUNT = 40;

const RESOLVED_KINDS = [
  {
    title: 'Docs were unreachable',
    severity: 'error',
    monitorId: 'mon_docs',
  },
  {
    title: 'Checkout API returned errors',
    severity: 'critical',
    monitorId: 'mon_checkout_api',
  },
  { title: 'Emails were delayed', severity: 'info', monitorId: null },
  {
    title: 'Marketing site was slow',
    severity: 'warning',
    monitorId: 'mon_marketing_site',
  },
] as const;

/**
 * Builds the resolved incidents, one a day going back from the newest.
 *
 * @returns The seeds, newest first.
 */
function resolvedSeeds(): readonly IncidentSeed[] {
  return Array.from({ length: RESOLVED_COUNT }, (_, index) => {
    const kind = RESOLVED_KINDS[index % RESOLVED_KINDS.length]!;
    const started = Date.UTC(2026, 11, 25, 14, 10) - index * 86_400_000;
    return {
      id: `inc_resolved_${String(index + 1).padStart(2, '0')}`,
      title: `${kind.title} (#${String(RESOLVED_COUNT - index)})`,
      severity: kind.severity,
      status: 'resolved',
      monitorId: kind.monitorId,
      components: [kind.monitorId ?? 'mon_auth'],
      startedAt: new Date(started).toISOString(),
      resolvedAt: new Date(started + 47 * 60_000).toISOString(),
    };
  });
}

/**
 * Builds a stored incident from a seed, through the schema the live client
 * parses with.
 *
 * @param seed - The hand-written fields.
 * @returns The incident.
 */
function incidentFrom(seed: IncidentSeed): Incident {
  return incidentSchema.parse({
    incident_id: seed.id,
    org_id: 'org_fixture',
    source: seed.monitorId === null ? 'manual' : 'monitor',
    monitor_id: seed.monitorId,
    dedup_key: seed.id,
    title: seed.title,
    severity: seed.severity,
    status: seed.status,
    components: seed.components,
    started_at: seed.startedAt,
    resolved_at: seed.resolvedAt ?? null,
    version: 1,
    created_at: seed.startedAt,
    updated_at: seed.resolvedAt ?? seed.startedAt,
  });
}

/**
 * Builds the default scenario's incidents.
 *
 * @returns The incidents, newest first.
 */
export function fixtureIncidents(): readonly Incident[] {
  return [...OPEN_SEEDS, ...resolvedSeeds()].map(incidentFrom);
}

/**
 * Whether an incident belongs in a list.
 *
 * @param incident - The incident.
 * @param state - Which incidents the list holds.
 * @returns True when it does.
 */
function isIn(incident: Incident, state: IncidentState): boolean {
  return (incident.status === 'resolved') === (state === 'resolved');
}

/**
 * Builds the fixture incident calls. The quiet scenario has nothing open.
 *
 * @param options - The scenario and the answer delay.
 * @returns The incidents client.
 */
export function createFixtureIncidents({
  scenario,
  delayMs,
}: Required<FixtureApiOptions>): IncidentsApi {
  const incidents =
    scenario === 'empty'
      ? []
      : fixtureIncidents().filter(
          (incident) => scenario !== 'quiet' || isIn(incident, 'resolved')
        );

  /**
   * Waits, then fails when the scenario fails every call.
   *
   * @param path - The path called.
   * @param signal - Aborts the wait.
   */
  async function answer(path: string, signal: AbortSignal | undefined) {
    await settle(delayMs, signal);
    if (scenario === 'error') {
      throw fixtureError({
        status: 503,
        code: 'SERVICE_UNAVAILABLE',
        message: 'Incidents are unavailable right now.',
        path,
      });
    }
  }

  return {
    async list({ state, cursor, limit, signal }) {
      await answer('/v1/incidents', signal);
      const listed = incidents.filter((incident) => isIn(incident, state));
      const start = cursor === undefined ? 0 : Number(cursor);
      const end = start + (limit ?? INCIDENT_PAGE_SIZE);
      return {
        items: listed.slice(start, end),
        next_cursor: end < listed.length ? String(end) : null,
        total: cursor === undefined ? listed.length : null,
        total_is_lower_bound: false,
      };
    },
  };
}
