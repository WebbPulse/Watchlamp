/** The part of the Watchlamp client that creates, changes and deletes monitors. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute } from '../api/client';
import { monitorSchema, type Monitor } from '../api/schemas';
import type { MonitorCreate, MonitorUpdate } from './schemas';

/** Every monitor write the live client calls, checked against the OpenAPI document. */
export const MONITOR_CHANGE_ROUTES = {
  createMonitor: { method: 'post', path: '/v1/monitors' },
  updateMonitor: { method: 'patch', path: '/v1/monitors/{monitor_id}' },
  deleteMonitor: { method: 'delete', path: '/v1/monitors/{monitor_id}' },
} as const satisfies Record<string, ApiRoute>;

/** What the dashboard changes about monitors. */
export interface MonitorChangesApi {
  /** Creates a monitor. */
  create(body: MonitorCreate): Promise<Monitor>;
  /** Changes a monitor, refused with 409 when `version` is stale. */
  update(monitorId: string, body: MonitorUpdate): Promise<Monitor>;
  /** Deletes a monitor. */
  remove(monitorId: string): Promise<void>;
}

/**
 * Fills a monitor's ID into a route's path.
 *
 * @param route - The route.
 * @param monitorId - The monitor's ID.
 * @returns The path.
 */
function pathOf(route: ApiRoute, monitorId: string): string {
  return route.path.replace('{monitor_id}', encodeURIComponent(monitorId));
}

/**
 * Builds the client for monitor changes over the Watchlamp API.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The client.
 */
export function createLiveMonitorChangesApi(
  http: ApiClient
): MonitorChangesApi {
  return {
    async create(body) {
      const response = await http.post(
        MONITOR_CHANGE_ROUTES.createMonitor.path,
        body,
        { parse: monitorSchema }
      );
      return response.data;
    },
    async update(monitorId, body) {
      const response = await http.patch(
        pathOf(MONITOR_CHANGE_ROUTES.updateMonitor, monitorId),
        body,
        { parse: monitorSchema }
      );
      return response.data;
    },
    async remove(monitorId) {
      await http.delete(pathOf(MONITOR_CHANGE_ROUTES.deleteMonitor, monitorId));
    },
  };
}
