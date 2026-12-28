/**
 * The status page calls of the Watchlamp API, as the dashboard makes them.
 */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ListOptions, ReadOptions } from './client';
import {
  statusPageDetailSchema,
  statusPageListSchema,
  statusPageSchema,
  type PageComponent,
  type StatusPage,
  type StatusPageDetail,
  type StatusPageList,
} from './schemas';

/** The most status pages one list page asks for. */
export const STATUS_PAGE_LIST_SIZE = 25;

/** Every status page route the live client calls, checked against OpenAPI. */
export const STATUS_PAGE_ROUTES = {
  listStatusPages: { method: 'get', path: '/v1/status-pages' },
  getStatusPage: { method: 'get', path: '/v1/status-pages/{page_id}' },
  updateStatusPage: { method: 'patch', path: '/v1/status-pages/{page_id}' },
} as const satisfies Record<string, ApiRoute>;

/**
 * A change to a status page, made against the version it was read at. Fields
 * left out are kept.
 */
export interface StatusPageChange {
  /** The version the change is based on; the API refuses a stale one. */
  readonly version: number;
  /** The whole new component list, in page order. */
  readonly components?: readonly PageComponent[];
  /** The new custom domain, or null to remove it. */
  readonly custom_domain?: string | null;
}

/** What the dashboard reads and changes about status pages. */
export interface StatusPagesApi {
  /** Lists one page of the org's status pages. */
  list(options?: ListOptions): Promise<StatusPageList>;
  /** Reads one status page with the state of its custom domain. */
  get(pageId: string, options?: ReadOptions): Promise<StatusPageDetail>;
  /** Changes one status page and answers with it as stored. */
  update(pageId: string, change: StatusPageChange): Promise<StatusPage>;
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
    async get(pageId, { signal } = {}): Promise<StatusPageDetail> {
      const response = await http.get(statusPagePath(pageId), {
        parse: statusPageDetailSchema,
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
    async update(pageId, change): Promise<StatusPage> {
      const response = await http.patch(statusPagePath(pageId), change, {
        parse: statusPageSchema,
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
