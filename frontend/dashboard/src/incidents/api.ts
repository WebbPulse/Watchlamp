/** The incidents part of the Watchlamp client. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions, ReadOptions } from '../api/client';
import {
  incidentPageSchema,
  incidentSchema,
  incidentUpdatePageSchema,
  postedUpdateSchema,
  type Incident,
  type IncidentCreate,
  type IncidentPage,
  type IncidentUpdateCreate,
  type IncidentUpdatePage,
  type PostedUpdate,
} from './schemas';

/** The most incidents one list page asks for. */
export const INCIDENT_PAGE_SIZE = 25;

/** Every incident route the live client calls, checked against the OpenAPI document. */
export const INCIDENT_ROUTES = {
  listIncidents: { method: 'get', path: '/v1/incidents' },
  declareIncident: { method: 'post', path: '/v1/incidents' },
  getIncident: { method: 'get', path: '/v1/incidents/{incident_id}' },
  listIncidentUpdates: {
    method: 'get',
    path: '/v1/incidents/{incident_id}/updates',
  },
  postIncidentUpdate: {
    method: 'post',
    path: '/v1/incidents/{incident_id}/updates',
  },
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
  /** Declares a manual incident with its first update. */
  declare(body: IncidentCreate): Promise<PostedUpdate>;
  /** Reads one incident. */
  get(incidentId: string, options?: ReadOptions): Promise<Incident>;
  /** Lists one page of an incident's updates, newest first. */
  updates(
    incidentId: string,
    options?: ListOptions
  ): Promise<IncidentUpdatePage>;
  /** Posts an update, refused with 409 when `version` is stale. */
  postUpdate(
    incidentId: string,
    body: IncidentUpdateCreate
  ): Promise<PostedUpdate>;
}

/**
 * Fills an incident's ID into a route's path.
 *
 * @param route - The route.
 * @param incidentId - The incident's ID.
 * @returns The path.
 */
function pathOf(route: ApiRoute, incidentId: string): string {
  return route.path.replace('{incident_id}', encodeURIComponent(incidentId));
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
    async declare(body) {
      const response = await http.post(
        INCIDENT_ROUTES.declareIncident.path,
        body,
        { parse: postedUpdateSchema }
      );
      return response.data;
    },
    async get(incidentId, { signal } = {}) {
      const response = await http.get(
        pathOf(INCIDENT_ROUTES.getIncident, incidentId),
        {
          parse: incidentSchema,
          ...(signal === undefined ? {} : { signal }),
        }
      );
      return response.data;
    },
    async updates(incidentId, { cursor, limit, signal } = {}) {
      const response = await http.get(
        pathOf(INCIDENT_ROUTES.listIncidentUpdates, incidentId),
        {
          parse: incidentUpdatePageSchema,
          query: { limit: limit ?? INCIDENT_PAGE_SIZE, cursor },
          ...(signal === undefined ? {} : { signal }),
        }
      );
      return response.data;
    },
    async postUpdate(incidentId, body) {
      const response = await http.post(
        pathOf(INCIDENT_ROUTES.postIncidentUpdate, incidentId),
        body,
        { parse: postedUpdateSchema }
      );
      return response.data;
    },
  };
}
