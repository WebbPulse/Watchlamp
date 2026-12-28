/** One incident and its updates, kept current while the page is open. */

import {
  invalidateQueries,
  setPolledQueryData,
  useInfiniteList,
  usePolledQuery,
  type InfiniteListResult,
} from '@webbpulse/api-client/react';

import { useWatchlampApi } from '../../api/context';
import type { DataSource } from '../../config';
import type { Incident, IncidentUpdate } from '../schemas';
import { refreshIncidentLists } from '../useIncidents';

/** How often the incident and its updates are reread, in milliseconds. */
const INCIDENT_POLL_MS = 30_000;

/**
 * The key one incident is cached under.
 *
 * @param source - The source the client reads from.
 * @param incidentId - The incident's ID.
 * @returns The key.
 */
function incidentKey(
  source: DataSource,
  incidentId: string
): readonly string[] {
  return ['incident', source, incidentId];
}

/**
 * The key one incident's updates are cached under.
 *
 * @param source - The source the client reads from.
 * @param incidentId - The incident's ID.
 * @returns The key.
 */
function updatesKey(source: DataSource, incidentId: string): readonly string[] {
  return ['incident-updates', source, incidentId];
}

/**
 * Reads one incident.
 *
 * @param incidentId - The incident's ID.
 * @returns The polled read.
 */
export function useIncident(incidentId: string) {
  const api = useWatchlampApi();
  return usePolledQuery(
    ({ signal }) => api.incidents.get(incidentId, { signal }),
    {
      queryKey: incidentKey(api.source, incidentId),
      intervalMs: INCIDENT_POLL_MS,
    }
  );
}

/**
 * Reads an incident's updates, newest first, page by page as they scroll.
 *
 * @param incidentId - The incident's ID.
 * @returns The list and the sentinel that reads on.
 */
export function useIncidentUpdates(
  incidentId: string
): InfiniteListResult<IncidentUpdate> {
  const api = useWatchlampApi();
  return useInfiniteList<IncidentUpdate>({
    queryKey: updatesKey(api.source, incidentId),
    fetchPage: (cursor, { signal }) =>
      api.incidents.updates(incidentId, { cursor, signal }),
    getKey: (update) => update.update_id,
    refetchInterval: INCIDENT_POLL_MS,
  });
}

/**
 * Shows an incident just read or changed, and rereads its updates and the
 * lists it is in.
 *
 * @param source - The source the client reads from.
 * @param incident - The incident as the API answered it.
 */
export function publishIncident(source: DataSource, incident: Incident): void {
  setPolledQueryData(incidentKey(source, incident.incident_id), incident);
  invalidateQueries([updatesKey(source, incident.incident_id)]);
  refreshIncidentLists(source);
}
