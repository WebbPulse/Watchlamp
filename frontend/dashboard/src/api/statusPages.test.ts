import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { fixtureStatusPages } from '../fixtures/fixtureStatusPages';
import { createStatusPagesApi, STATUS_PAGE_LIST_SIZE } from './statusPages';

const [page] = fixtureStatusPages();

/**
 * Builds the status page client over a fetch that answers with one body.
 *
 * @param body - The JSON body to answer with.
 * @returns The client and the requests it sent.
 */
function statusPagesAnswering(body: unknown) {
  const seen: Request[] = [];
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    fetch: (input, init) => {
      seen.push(new Request(input, init));
      return Promise.resolve(Response.json(body));
    },
    retries: 0,
    probePath: null,
    shareReads: false,
  });
  return { statusPages: createStatusPagesApi(http), seen };
}

describe('createStatusPagesApi', () => {
  it('lists a page with the page size and cursor', async () => {
    const { statusPages, seen } = statusPagesAnswering({
      items: [page],
      next_cursor: null,
      total: 1,
      total_is_lower_bound: false,
    });

    const list = await statusPages.list({ cursor: 'c1' });

    expect(list.items).toEqual([page]);
    expect(list.total).toBe(1);
    const url = new URL(seen[0]!.url);
    expect(url.pathname).toBe('/v1/status-pages');
    expect(url.searchParams.get('cursor')).toBe('c1');
    expect(url.searchParams.get('limit')).toBe(String(STATUS_PAGE_LIST_SIZE));
  });

  it('reads one page by its encoded id', async () => {
    const detail = { ...page, custom_domain_status: null };
    const { statusPages, seen } = statusPagesAnswering(detail);

    await expect(statusPages.get('page/1')).resolves.toEqual(detail);
    expect(new URL(seen[0]!.url).pathname).toBe('/v1/status-pages/page%2F1');
  });
});

describe('update', () => {
  it('sends the version and components as a PATCH', async () => {
    const { statusPages, seen } = statusPagesAnswering(page);
    const { components } = page!;

    await expect(
      statusPages.update('page/1', { version: 3, components })
    ).resolves.toEqual(page);

    expect(seen[0]!.method).toBe('PATCH');
    expect(new URL(seen[0]!.url).pathname).toBe('/v1/status-pages/page%2F1');
    await expect(seen[0]!.json()).resolves.toEqual({ version: 3, components });
  });
});
