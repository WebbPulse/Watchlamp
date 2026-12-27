/**
 * The typed client of the Watchlamp API the dashboard reads through. The live
 * implementation calls the routes `backend/openapi.json` declares and parses
 * every body with the schemas in `schemas.ts`.
 */

import type { ApiClient } from '@webbpulse/api-client';

import type { DataSource } from '../config';
import {
  monitorPageSchema,
  monitorSchema,
  type Monitor,
  type MonitorPage,
} from './schemas';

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

/** The options of a single read. */
export interface ReadOptions {
  /** Aborts the request. */
  readonly signal?: AbortSignal | undefined;
}

/** Everything the dashboard reads from Watchlamp. */
export interface WatchlampApi {
  /** Where the data comes from, so the frame can mark fixture data. */
  readonly source: DataSource;
  /**
   * Whether a tenant session exists to read with. The dashboard sends no
   * tenant request without one, since the API would refuse it.
   */
  readonly signedIn: boolean;
  /** Lists one page of the org's monitors. */
  listMonitors(options?: ListOptions): Promise<MonitorPage>;
  /** Reads one monitor. */
  getMonitor(monitorId: string, options?: ReadOptions): Promise<Monitor>;
}

/** What {@link createLiveApi} builds the client from. */
export interface LiveApiOptions {
  /** The HTTP client bound to the API origin. */
  readonly http: ApiClient;
  /** Whether a tenant session exists. */
  readonly signedIn: boolean;
}

/**
 * Builds the client that reads the Watchlamp API.
 *
 * @param options - The HTTP client and whether a session exists.
 * @returns The live client.
 */
export function createLiveApi({
  http,
  signedIn,
}: LiveApiOptions): WatchlampApi {
  return {
    source: 'live',
    signedIn,
    async listMonitors(options: ListOptions = {}): Promise<MonitorPage> {
      const response = await http.get(API_ROUTES.listMonitors.path, {
        parse: monitorPageSchema,
        query: {
          limit: options.limit ?? MONITOR_PAGE_SIZE,
          cursor: options.cursor,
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
