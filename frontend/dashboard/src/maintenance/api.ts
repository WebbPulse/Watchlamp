/** The maintenance part of the Watchlamp client. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions, ReadOptions } from '../api/client';
import {
  maintenancePageSchema,
  maintenanceWindowSchema,
  type MaintenanceCreate,
  type MaintenancePage,
  type MaintenanceUpdate,
  type MaintenanceWindow,
} from './schemas';

/**
 * The most windows one list page asks for: all the API allows, because pages
 * come newest created first and a window in progress may be on a later one.
 */
export const MAINTENANCE_PAGE_SIZE = 100;

/** Every maintenance route the live client calls, checked against the OpenAPI document. */
export const MAINTENANCE_ROUTES = {
  listMaintenance: { method: 'get', path: '/v1/maintenance' },
  scheduleMaintenance: { method: 'post', path: '/v1/maintenance' },
  getMaintenance: { method: 'get', path: '/v1/maintenance/{maintenance_id}' },
  updateMaintenance: {
    method: 'patch',
    path: '/v1/maintenance/{maintenance_id}',
  },
  cancelMaintenance: {
    method: 'delete',
    path: '/v1/maintenance/{maintenance_id}',
  },
} as const satisfies Record<string, ApiRoute>;

/** What the dashboard does with maintenance windows. */
export interface MaintenanceApi {
  /** Lists one page of windows, newest created first. */
  list(options?: ListOptions): Promise<MaintenancePage>;
  /** Schedules a window. */
  schedule(body: MaintenanceCreate): Promise<MaintenanceWindow>;
  /** Reads one window. */
  get(maintenanceId: string, options?: ReadOptions): Promise<MaintenanceWindow>;
  /** Changes a window, refused with 409 when `version` is stale. */
  update(
    maintenanceId: string,
    body: MaintenanceUpdate
  ): Promise<MaintenanceWindow>;
  /** Cancels a window, which deletes it. */
  cancel(maintenanceId: string): Promise<void>;
}

/**
 * Fills a window's ID into a route's path.
 *
 * @param route - The route.
 * @param maintenanceId - The window's ID.
 * @returns The path.
 */
function pathOf(route: ApiRoute, maintenanceId: string): string {
  return route.path.replace(
    '{maintenance_id}',
    encodeURIComponent(maintenanceId)
  );
}

/**
 * Builds the maintenance client over the Watchlamp API.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The client.
 */
export function createLiveMaintenanceApi(http: ApiClient): MaintenanceApi {
  return {
    async list({ cursor, limit, signal } = {}) {
      const response = await http.get(MAINTENANCE_ROUTES.listMaintenance.path, {
        parse: maintenancePageSchema,
        query: { limit: limit ?? MAINTENANCE_PAGE_SIZE, cursor },
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
    async schedule(body) {
      const response = await http.post(
        MAINTENANCE_ROUTES.scheduleMaintenance.path,
        body,
        { parse: maintenanceWindowSchema }
      );
      return response.data;
    },
    async get(maintenanceId, options = {}) {
      const response = await http.get(
        pathOf(MAINTENANCE_ROUTES.getMaintenance, maintenanceId),
        {
          parse: maintenanceWindowSchema,
          ...(options.signal === undefined ? {} : { signal: options.signal }),
        }
      );
      return response.data;
    },
    async update(maintenanceId, body) {
      const response = await http.patch(
        pathOf(MAINTENANCE_ROUTES.updateMaintenance, maintenanceId),
        body,
        { parse: maintenanceWindowSchema }
      );
      return response.data;
    },
    async cancel(maintenanceId) {
      await http.delete(
        pathOf(MAINTENANCE_ROUTES.cancelMaintenance, maintenanceId)
      );
    },
  };
}
