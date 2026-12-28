/** The incidents the fixture data source holds. */

import {
  INCIDENT_PAGE_SIZE,
  type IncidentsApi,
  type IncidentState,
} from '../incidents/api';
import {
  incidentSchema,
  incidentUpdateSchema,
  type Incident,
  type IncidentUpdate,
} from '../incidents/schemas';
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

/** What the first update of a fixture incident says. */
const OPENING_TEXT =
  'We are looking into this.\n\nChecks from two regions &amp; our own logs agree.';

/** What the latest update says once an incident has moved on. */
const PROGRESS_TEXT: Readonly<Record<Incident['status'], string>> = {
  investigating: OPENING_TEXT,
  identified: 'We found the cause and are working on a fix.',
  monitoring: 'A fix is in place. We are watching the results.',
  resolved: 'Everything is working again.',
};

/**
 * Builds one update, through the schema the live client parses with.
 *
 * @param incident - The incident it belongs to.
 * @param number - Its place in the incident's history, from one.
 * @param status - The status it moves the incident to.
 * @param body - Its text, as stored.
 * @param postedAt - When it was posted.
 * @returns The update.
 */
function updateFrom(
  incident: Incident,
  number: number,
  status: Incident['status'],
  body: string,
  postedAt: string
): IncidentUpdate {
  return incidentUpdateSchema.parse({
    update_id: `${incident.incident_id}_update_${String(number)}`,
    incident_id: incident.incident_id,
    org_id: incident.org_id,
    status,
    body,
    posted_at: postedAt,
  });
}

/**
 * Builds the updates an incident starts out with: the opening one and, when it
 * has moved on, the one that says so.
 *
 * @param incident - The incident.
 * @returns The updates, newest first.
 */
function firstUpdates(incident: Incident): readonly IncidentUpdate[] {
  const opening = updateFrom(
    incident,
    0,
    'investigating',
    OPENING_TEXT,
    incident.started_at
  );
  if (incident.status === 'investigating') {
    return [opening];
  }
  const postedAt =
    incident.resolved_at ??
    new Date(Date.parse(incident.started_at) + 20 * 60_000).toISOString();
  return [
    updateFrom(
      incident,
      1,
      incident.status,
      PROGRESS_TEXT[incident.status],
      postedAt
    ),
    opening,
  ];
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
  const updates = new Map<string, readonly IncidentUpdate[]>();
  let declared = 0;
  let incidents: readonly Incident[] =
    scenario === 'empty'
      ? []
      : fixtureIncidents().filter(
          (incident) => scenario !== 'quiet' || isIn(incident, 'resolved')
        );

  /**
   * Reads an incident's updates.
   *
   * @param incident - The incident.
   * @returns The updates, newest first.
   */
  function updatesOf(incident: Incident): readonly IncidentUpdate[] {
    return updates.get(incident.incident_id) ?? firstUpdates(incident);
  }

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

  /**
   * Finds an incident, or fails as the API does when there is none.
   *
   * @param incidentId - The incident's ID.
   * @returns The incident.
   * @throws When no incident has the ID.
   */
  function found(incidentId: string): Incident {
    const incident = incidents.find((held) => held.incident_id === incidentId);
    if (incident === undefined) {
      throw fixtureError({
        status: 404,
        code: 'NOT_FOUND',
        message: 'Incident not found.',
        path: `/v1/incidents/${incidentId}`,
      });
    }
    return incident;
  }

  return {
    async declare({ title, severity, status, body, components = [] }) {
      await answer('/v1/incidents', undefined);
      const now = new Date().toISOString();
      declared += 1;
      const incident = incidentFrom({
        id: `inc_declared_${String(declared)}`,
        title,
        severity,
        status,
        monitorId: null,
        components,
        startedAt: now,
      });
      const update = updateFrom(incident, 0, status, body, now);
      updates.set(incident.incident_id, [update]);
      incidents = [incident, ...incidents];
      return { ...update, incident };
    },
    async get(incidentId, { signal } = {}) {
      await answer(`/v1/incidents/${incidentId}`, signal);
      return found(incidentId);
    },
    async updates(incidentId, { cursor, limit, signal } = {}) {
      await answer(`/v1/incidents/${incidentId}/updates`, signal);
      const listed = updatesOf(found(incidentId));
      const start = cursor === undefined ? 0 : Number(cursor);
      const end = start + (limit ?? INCIDENT_PAGE_SIZE);
      return {
        items: listed.slice(start, end),
        next_cursor: end < listed.length ? String(end) : null,
        total: cursor === undefined ? listed.length : null,
        total_is_lower_bound: false,
      };
    },
    async postUpdate(incidentId, { status, body, version }) {
      const path = `/v1/incidents/${incidentId}/updates`;
      await answer(path, undefined);
      const current = found(incidentId);
      if (version !== current.version || current.status === 'resolved') {
        throw fixtureError({
          status: 409,
          code:
            version === current.version
              ? 'INCIDENT_RESOLVED'
              : 'VERSION_CONFLICT',
          message: 'The update was refused.',
          path,
        });
      }
      const now = new Date().toISOString();
      const incident: Incident = {
        ...current,
        status,
        version: version + 1,
        updated_at: now,
        resolved_at: status === 'resolved' ? now : null,
      };
      const update = updateFrom(incident, version + 1, status, body, now);
      updates.set(incidentId, [update, ...updatesOf(current)]);
      incidents = incidents.map((held) =>
        held.incident_id === incidentId ? incident : held
      );
      return { ...update, incident };
    },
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
