/**
 * The typed client of the Watchlamp API the dashboard reads through. The live
 * implementation calls the routes `backend/openapi.json` declares and parses
 * every body with the schemas in `schemas.ts`.
 */

import type { ApiClient } from '@webbpulse/api-client';

import { createLiveAlertsApi, type AlertsApi } from '../alerts/api';
import type { DataSource } from '../config';
import {
  createLiveMaintenanceApi,
  type MaintenanceApi,
} from '../maintenance/api';
import { createLiveChecksApi, type ChecksApi } from '../monitors/checks/api';
import {
  createLiveMonitorChangesApi,
  type MonitorChangesApi,
} from '../monitors/api';
import {
  monitorPageSchema,
  monitorSchema,
  type Monitor,
  type MonitorPage,
} from './schemas';
import { createStatusPagesApi, type StatusPagesApi } from './statusPages';

/** The most monitors one list page asks for. */
export const MONITOR_PAGE_SIZE = 25;

/** An API route the live client calls, as `backend/openapi.json` names it. */
export interface ApiRoute {
  /** The lower-case HTTP method. */
  readonly method: 'get' | 'post' | 'patch' | 'delete';
  /** The OpenAPI path template. */
  readonly path: string;
}

/** Every route the live client calls, checked against the OpenAPI document. */
export const API_ROUTES = {
  listMonitors: { method: 'get', path: '/v1/monitors' },
  getMonitor: { method: 'get', path: '/v1/monitors/{monitor_id}' },
} as const satisfies Record<string, ApiRoute>;

/** The paging options of a list call. */
export interface ListOptions {
  /** The cursor the previous page returned; omitted for the first page. */
  readonly cursor?: string | undefined;
  /** The most items to return, 1 to 100. */
  readonly limit?: number | undefined;
  /** Aborts the request. */
  readonly signal?: AbortSignal | undefined;
}

/** What narrows the monitor list. A part left empty narrows nothing. */
export interface MonitorListFilter {
  /** The states to list, or none for every state. */
  readonly states?: readonly Monitor['state'][] | undefined;
  /** Text the name or address holds, in any case. */
  readonly search?: string | undefined;
}

/** The paging and filter options of the monitor list. */
export interface MonitorListOptions extends ListOptions, MonitorListFilter {}

/** The options of a single read. */
export interface ReadOptions {
  /** Aborts the request. */
  readonly signal?: AbortSignal | undefined;
}

/** Everything the dashboard reads from Watchlamp. */
export interface WatchlampApi {
  /** Where the data comes from, so the frame can mark fixture data. */
  readonly source: DataSource;
  /** The channels alerts go to. */
  readonly alerts: AlertsApi;
  /** Lists one page of the org's monitors, narrowed by any filter given. */
  listMonitors(options?: MonitorListOptions): Promise<MonitorPage>;
  /** Reads one monitor. */
  getMonitor(monitorId: string, options?: ReadOptions): Promise<Monitor>;
  /** A monitor's stored checks and daily uptime. */
  readonly checks: ChecksApi;
  /** The org's status pages. */
  readonly statusPages: StatusPagesApi;
  /** Schedules, reads, changes and cancels maintenance windows. */
  readonly maintenance: MaintenanceApi;
  /** Creates, changes and deletes monitors. */
  readonly monitorChanges: MonitorChangesApi;
}

/** What {@link createLiveApi} builds the client from. */
export interface LiveApiOptions {
  /** The HTTP client bound to the API origin and the session. */
  readonly http: ApiClient;
}

/**
 * Builds the client that reads the Watchlamp API.
 *
 * @param options - The HTTP client.
 * @returns The live client.
 */
export function createLiveApi({ http }: LiveApiOptions): WatchlampApi {
  return {
    source: 'live',
    statusPages: createStatusPagesApi(http),
    maintenance: createLiveMaintenanceApi(http),
    alerts: createLiveAlertsApi(http),
    monitorChanges: createLiveMonitorChangesApi(http),
    checks: createLiveChecksApi(http),
    async listMonitors(options: MonitorListOptions = {}): Promise<MonitorPage> {
      const response = await http.get(API_ROUTES.listMonitors.path, {
        parse: monitorPageSchema,
        query: {
          limit: options.limit ?? MONITOR_PAGE_SIZE,
          cursor: options.cursor,
          state: options.states?.join(',') || undefined,
          q: options.search || undefined,
        },
        ...signalOf(options),
      });
      return response.data;
    },
    async getMonitor(
      monitorId: string,
      options: ReadOptions = {}
    ): Promise<Monitor> {
      const path = API_ROUTES.getMonitor.path.replace(
        '{monitor_id}',
        encodeURIComponent(monitorId)
      );
      const response = await http.get(path, {
        parse: monitorSchema,
        ...signalOf(options),
      });
      return response.data;
    },
  };
}

/**
 * Picks the abort signal out of call options, leaving the key out when none
 * was given.
 *
 * @param options - The call options.
 * @returns An object holding the signal, or an empty object.
 */
function signalOf(options: ReadOptions): { signal?: AbortSignal } {
  return options.signal === undefined ? {} : { signal: options.signal };
}
