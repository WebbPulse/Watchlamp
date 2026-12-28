/**
 * The fixture source's status pages, shaped exactly like the API's.
 */

import {
  statusPageSchema,
  type CustomDomainStatus,
  type PageComponent,
  type StatusPage,
  type StatusPageDetail,
  type StatusPageList,
} from '../api/schemas';
import { STATUS_PAGE_LIST_SIZE, type StatusPagesApi } from '../api/statusPages';
import { fixtureError, settle } from './answers';
import type { FixtureApiOptions } from './fixtureApi';

/** One hand-written fixture status page, before the shared defaults. */
interface StatusPageSeed {
  readonly id: string;
  readonly slug: string;
  readonly title: string;
  readonly customDomain?: string;
  readonly components: readonly PageComponent[];
}

const SEEDS: readonly StatusPageSeed[] = [
  {
    id: 'page_storefront',
    slug: 'example-store',
    title: 'Example Store status',
    components: [
      { monitor_id: 'mon_marketing_site', name: 'Website', group: null },
      { monitor_id: 'mon_checkout_api', name: 'Checkout', group: 'Shopping' },
      { monitor_id: 'mon_search', name: 'Product search', group: 'Shopping' },
      { monitor_id: 'mon_auth', name: 'Sign-in', group: 'Accounts' },
    ],
  },
  {
    id: 'page_developers',
    slug: 'example-developers',
    title: 'Developer platform',
    customDomain: 'status.example.com',
    components: [
      { monitor_id: 'mon_docs', name: 'Documentation', group: null },
    ],
  },
  {
    id: 'page_new',
    slug: 'example-internal',
    title: 'Internal tools',
    components: [],
  },
];

/** The fixture domain whose page record is found and certificate is not. */
const HALF_SET_UP_DOMAIN = 'status.example.com';

/**
 * The state of a fixture page's custom domain. The seeded domain still needs
 * its certificate record, and any other one still needs its first record.
 *
 * @param page - The status page.
 * @returns The state, or null without a custom domain.
 */
function fixtureDomainStatus(page: StatusPage): CustomDomainStatus | null {
  const { custom_domain: domain, page_id: pageId } = page;
  if (domain === null) {
    return null;
  }
  const isHalfSetUp = domain === HALF_SET_UP_DOMAIN;
  return {
    state: 'pending_dns',
    reason: isHalfSetUp ? 'validation_record_missing' : 'cname_missing',
    target: {
      name: domain,
      type: 'CNAME',
      value: `${pageId}.status.example.net`,
    },
    validation_record: isHalfSetUp
      ? {
          name: `_3f1c0a9e7b5d42688c1e.${domain}`,
          type: 'CNAME',
          value: '_a94d1c7e20b84f35a6d2.validations.example.net',
        }
      : null,
  };
}

/**
 * Builds the default scenario's status pages.
 *
 * @returns The status pages in list order.
 */
export function fixtureStatusPages(): readonly StatusPage[] {
  return SEEDS.map((seed, index) => {
    const created = Date.UTC(2026, 10, 9, 9, 0) + index * 3_600_000;
    return statusPageSchema.parse({
      page_id: seed.id,
      org_id: 'org_fixture',
      slug: seed.slug,
      title: seed.title,
      components: seed.components,
      theme: {},
      custom_domain: seed.customDomain ?? null,
      version: 1,
      created_at: new Date(created).toISOString(),
      updated_at: new Date(created + 86_400_000).toISOString(),
    });
  });
}

/**
 * Builds the fixture status page calls.
 *
 * @param options - The scenario and the answer delay.
 * @returns The status page client.
 */
export function createFixtureStatusPages({
  scenario,
  delayMs,
}: Required<FixtureApiOptions>): StatusPagesApi {
  const pages = scenario === 'empty' ? [] : [...fixtureStatusPages()];

  /**
   * Waits, then fails when the scenario fails every call.
   *
   * @param path - The path called.
   * @param signal - Aborts the wait.
   */
  async function answer(path: string, signal: AbortSignal | undefined) {
    await settle(delayMs, signal);
    if (scenario === 'error') {
      throw fixtureError({
        status: 503,
        code: 'SERVICE_UNAVAILABLE',
        message: 'Status pages are unavailable right now.',
        path,
      });
    }
  }

  return {
    async list({ cursor, limit, signal } = {}): Promise<StatusPageList> {
      await answer('/v1/status-pages', signal);
      const start = cursor === undefined ? 0 : Number(cursor);
      const end = start + (limit ?? STATUS_PAGE_LIST_SIZE);
      return {
        items: pages.slice(start, end),
        next_cursor: end < pages.length ? String(end) : null,
        total: cursor === undefined ? pages.length : null,
      };
    },
    async get(pageId, { signal } = {}): Promise<StatusPageDetail> {
      const path = `/v1/status-pages/${pageId}`;
      await answer(path, signal);
      const page = pages.find((item) => item.page_id === pageId);
      if (page === undefined) {
        throw fixtureError({
          status: 404,
          code: 'NOT_FOUND',
          message: 'Status page not found.',
          path,
        });
      }
      return { ...page, custom_domain_status: fixtureDomainStatus(page) };
    },
    async update(pageId, { version, ...change }): Promise<StatusPage> {
      const path = `/v1/status-pages/${pageId}`;
      await answer(path, undefined);
      const index = pages.findIndex((item) => item.page_id === pageId);
      const current = pages[index];
      if (current === undefined) {
        throw fixtureError({
          status: 404,
          code: 'NOT_FOUND',
          message: 'Status page not found.',
          path,
          method: 'PATCH',
        });
      }
      if (current.version !== version) {
        throw fixtureError({
          status: 409,
          code: 'VERSION_CONFLICT',
          message: 'The status page changed since it was read.',
          path,
          method: 'PATCH',
        });
      }
      const updated = statusPageSchema.parse({
        ...current,
        ...change,
        version: version + 1,
        updated_at: new Date().toISOString(),
      });
      pages[index] = updated;
      return updated;
    },
  };
}
