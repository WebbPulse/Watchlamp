/** The typed client of a monitor's stored checks and daily uptime. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions, ReadOptions } from '../../api/client';
import {
  checkResultPageSchema,
  monitorUptimeSchema,
  type CheckOutcome,
  type CheckResultPage,
  type MonitorUptime,
} from './schemas';

/** How many days the API keeps a monitor's checks for. */
export const CHECK_RETENTION_DAYS = 30;

/** The most days of uptime the API answers with. */
export const UPTIME_DAYS = 90;

/** Every route the live client calls, checked against the OpenAPI document. */
export const CHECK_ROUTES = {
  listChecks: { method: 'get', path: '/v1/monitors/{monitor_id}/results' },
  getUptime: { method: 'get', path: '/v1/monitors/{monitor_id}/uptime' },
} as const satisfies Record<string, ApiRoute>;

/** Which of a monitor's checks to list. */
export interface CheckFilter {
  /** Only checks that found this. */
  readonly outcome?: CheckOutcome | undefined;
  /** Only checks run from this region. */
  readonly region?: string | undefined;
}

/** The options of a check list call. */
export interface CheckListOptions extends ListOptions, CheckFilter {
  /** Whether the first page counts the whole list. The API does by default. */
  readonly includeTotal?: boolean | undefined;
}

/** Everything the dashboard reads about a monitor's checks. */
export interface ChecksApi {
  /** Lists one page of a monitor's checks, newest first. */
  list(monitorId: string, options?: CheckListOptions): Promise<CheckResultPage>;
  /** Reads a monitor's last 90 UTC days of uptime and response times. */
  uptime(monitorId: string, options?: ReadOptions): Promise<MonitorUptime>;
}

/**
 * Fills a monitor's id into a route's path.
 *
 * @param route - The route, whose path names `{monitor_id}`.
 * @param monitorId - The monitor's id.
 * @returns The path to request.
 */
function monitorPath(route: ApiRoute, monitorId: string): string {
  return route.path.replace('{monitor_id}', encodeURIComponent(monitorId));
}

/**
 * Builds the client that reads checks through the Watchlamp API.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The live client.
 */
export function createLiveChecksApi(http: ApiClient): ChecksApi {
  return {
    async list(monitorId, options = {}) {
      const { signal } = options;
      const response = await http.get(
        monitorPath(CHECK_ROUTES.listChecks, monitorId),
        {
          parse: checkResultPageSchema,
          query: {
            outcome: options.outcome,
            region: options.region,
            limit: options.limit,
            cursor: options.cursor,
            include_total: options.includeTotal,
          },
          ...(signal === undefined ? {} : { signal }),
        }
      );
      return response.data;
    },
    async uptime(monitorId, { signal } = {}) {
      const response = await http.get(
        monitorPath(CHECK_ROUTES.getUptime, monitorId),
        {
          parse: monitorUptimeSchema,
          query: { days: UPTIME_DAYS },
          ...(signal === undefined ? {} : { signal }),
        }
      );
      return response.data;
    },
  };
}
