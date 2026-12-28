/**
 * The status page calls of the Watchlamp API, as the dashboard makes them.
 */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions, ReadOptions } from './client';
import {
  statusPageListSchema,
  statusPageSchema,
  type StatusPage,
  type StatusPageList,
} from './schemas';

/** The most status pages one list page asks for. */
export const STATUS_PAGE_LIST_SIZE = 25;

/** Every status page route the live client calls, checked against OpenAPI. */
export const STATUS_PAGE_ROUTES = {
  listStatusPages: { method: 'get', path: '/v1/status-pages' },
  getStatusPage: { method: 'get', path: '/v1/status-pages/{page_id}' },
} as const satisfies Record<string, ApiRoute>;

/** What the dashboard reads about status pages. */
export interface StatusPagesApi {
  /** Lists one page of the org's status pages. */
  list(options?: ListOptions): Promise<StatusPageList>;
  /** Reads one status page. */
  get(pageId: string, options?: ReadOptions): Promise<StatusPage>;
}

/**
 * Builds the live status page calls.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The status page client.
 */
export function createStatusPagesApi(http: ApiClient): StatusPagesApi {
  return {
    async list({ cursor, limit, signal } = {}): Promise<StatusPageList> {
      const response = await http.get(STATUS_PAGE_ROUTES.listStatusPages.path, {
        parse: statusPageListSchema,
        query: { limit: limit ?? STATUS_PAGE_LIST_SIZE, cursor },
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
    async get(pageId, { signal } = {}): Promise<StatusPage> {
      const response = await http.get(statusPagePath(pageId), {
        parse: statusPageSchema,
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
  };
}

/**
 * The API path of one status page.
 *
 * @param pageId - The status page's ID.
 * @returns The path with the ID encoded.
 */
function statusPagePath(pageId: string): string {
  return STATUS_PAGE_ROUTES.getStatusPage.path.replace(
    '{page_id}',
    encodeURIComponent(pageId)
  );
}
