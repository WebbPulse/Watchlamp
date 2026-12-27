import type { Incident, StatusDocument } from './status';

/** How many days back the renderer publishes resolved incidents. */
export const RECENT_INCIDENT_DAYS = 14;

/** The most resolved incidents the renderer publishes. */
export const MAX_RECENT_INCIDENTS = 20;

const DAY_MS = 24 * 60 * 60 * 1000;

/** What the document says about the incidents on one day. */
export type DayIncidents =
  | {
      /** Every incident that overlapped the day is in the document. */
      readonly kind: 'covered';
      /** The incidents that overlapped it, oldest first. */
      readonly incidents: readonly Incident[];
    }
  | {
      /** The day is older than the incidents the document publishes. */
      readonly kind: 'unpublished';
      /** The first day whose incidents are all published, as an ISO date, or null when unknown. */
      readonly since: string | null;
    };

/**
 * Finds the earliest moment from which the document holds every incident: the
 * renderer drops incidents resolved more than {@link RECENT_INCIDENT_DAYS} ago,
 * and once it publishes {@link MAX_RECENT_INCIDENTS} it drops older ones too.
 *
 * @param document - The status document.
 * @returns The moment in epoch milliseconds, or null when `generated_at` is not a time.
 */
export function incidentCoverageStart(
  document: Pick<StatusDocument, 'generated_at' | 'incidents'>
): number | null {
  const generated = Date.parse(document.generated_at);
  if (Number.isNaN(generated)) {
    return null;
  }
  const window = generated - RECENT_INCIDENT_DAYS * DAY_MS;
  if (document.incidents.recent.length < MAX_RECENT_INCIDENTS) {
    return window;
  }
  const resolved = document.incidents.recent.flatMap((incident) => {
    const at =
      incident.resolved_at === null
        ? Number.NaN
        : Date.parse(incident.resolved_at);
    return Number.isNaN(at) ? [] : [at];
  });
  return resolved.length === 0
    ? window
    : Math.max(window, Math.min(...resolved));
}

/**
 * Whether an incident touched a component: an incident naming no components
 * affects the whole page.
 *
 * @param incident - The incident.
 * @param componentId - The component.
 * @returns True when it applies.
 */
function affects(incident: Incident, componentId: string): boolean {
  return (
    incident.components.length === 0 ||
    incident.components.includes(componentId)
  );
}

/**
 * Whether an incident was open at any moment of a UTC day.
 *
 * @param incident - The incident.
 * @param start - The day's first moment, in epoch milliseconds.
 * @returns True when it overlapped the day.
 */
function overlaps(incident: Incident, start: number): boolean {
  const started = Date.parse(incident.started_at);
  if (Number.isNaN(started) || started >= start + DAY_MS) {
    return false;
  }
  if (incident.resolved_at === null) {
    return true;
  }
  const resolved = Date.parse(incident.resolved_at);
  return Number.isNaN(resolved) || resolved >= start;
}

/**
 * Formats an epoch time as its ISO date in UTC.
 *
 * @param at - The time, in epoch milliseconds.
 * @returns The date, such as `2026-11-25`.
 */
function isoDay(at: number): string {
  return new Date(at).toISOString().slice(0, 10);
}

/**
 * Lists the incidents that touched a component on one UTC day, or says that
 * the document does not publish that far back.
 *
 * @param document - The status document.
 * @param componentId - The component.
 * @param day - The ISO date.
 * @returns The day's incidents, or why they cannot be listed.
 */
export function incidentsOnDay(
  document: Pick<StatusDocument, 'generated_at' | 'incidents'>,
  componentId: string,
  day: string
): DayIncidents {
  const start = Date.parse(`${day}T00:00:00Z`);
  const coverage = incidentCoverageStart(document);
  if (coverage === null || Number.isNaN(start)) {
    return { kind: 'unpublished', since: null };
  }
  if (start < coverage) {
    return {
      kind: 'unpublished',
      since: isoDay(Math.ceil(coverage / DAY_MS) * DAY_MS),
    };
  }
  const seen = new Set<string>();
  const incidents = [...document.incidents.open, ...document.incidents.recent]
    .filter((incident) => {
      if (seen.has(incident.id)) {
        return false;
      }
      seen.add(incident.id);
      return affects(incident, componentId) && overlaps(incident, start);
    })
    .sort(
      (left, right) =>
        Date.parse(left.started_at) - Date.parse(right.started_at)
    );
  return { kind: 'covered', incidents };
}
