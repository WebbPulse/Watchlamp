/** The incidents part of the Watchlamp client. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions } from '../api/client';
import { incidentPageSchema, type IncidentPage } from './schemas';

/** The most incidents one list page asks for. */
export const INCIDENT_PAGE_SIZE = 25;

/** Every incident route the live client calls, checked against the OpenAPI document. */
export const INCIDENT_ROUTES = {
  listIncidents: { method: 'get', path: '/v1/incidents' },
} as const satisfies Record<string, ApiRoute>;

/** Which incidents a list holds: the ones still open, or the resolved ones. */
export type IncidentState = 'open' | 'resolved';

/** The options of an incident list call. */
export interface IncidentListOptions extends ListOptions {
  /** Which incidents to list. */
  readonly state: IncidentState;
}

/** What the dashboard does with incidents. */
export interface IncidentsApi {
  /** Lists one page of the org's open or resolved incidents, newest first. */
  list(options: IncidentListOptions): Promise<IncidentPage>;
}

/**
 * Builds the incidents client over the Watchlamp API.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The client.
 */
export function createLiveIncidentsApi(http: ApiClient): IncidentsApi {
  return {
    async list({ state, cursor, limit, signal }) {
      const response = await http.get(INCIDENT_ROUTES.listIncidents.path, {
        parse: incidentPageSchema,
        query: { state, limit: limit ?? INCIDENT_PAGE_SIZE, cursor },
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
  };
}
