import {
  ApiError,
  ApiResponseValidationError,
  createApiClient,
} from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { fixtureMonitors } from '../fixtures/fixtureApi';
import { createLiveApi, MONITOR_PAGE_SIZE } from './client';

/** One request the fake fetch saw. */
interface SeenRequest {
  readonly url: string;
  readonly method: string;
}

/**
 * Builds a live client over a fetch that answers every request with one body.
 *
 * @param status - The status to answer with.
 * @param body - The JSON body to answer with.
 * @returns The client and the requests it sent.
 */
function liveApiAnswering(status: number, body: unknown) {
  const seen: SeenRequest[] = [];
  const fetchStub: typeof fetch = (input, init) => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.href
          : input.url;
    seen.push({ url, method: init?.method ?? 'GET' });
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      })
    );
  };
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    fetch: fetchStub,
    retries: 0,
    probePath: null,
    shareReads: false,
  });
  return { api: createLiveApi({ http }), seen };
}

const [monitor] = fixtureMonitors();

describe('createLiveApi', () => {
  it('lists a page of monitors with the page size and cursor', async () => {
    const { api, seen } = liveApiAnswering(200, {
      items: [monitor],
      next_cursor: 'c2',
    });

    const page = await api.listMonitors({ cursor: 'c1' });

    expect(page.items).toEqual([monitor]);
    expect(page.next_cursor).toBe('c2');
    expect(page.total).toBeUndefined();
    const url = new URL(seen[0]!.url);
    expect(url.pathname).toBe('/v1/monitors');
    expect(url.searchParams.get('limit')).toBe(String(MONITOR_PAGE_SIZE));
    expect(url.searchParams.get('cursor')).toBe('c1');
  });

  it('sends the states and the search', async () => {
    const { api, seen } = liveApiAnswering(200, {
      items: [],
      next_cursor: null,
    });

    await api.listMonitors({ states: ['down', 'degraded'], search: 'a&b' });

    const { searchParams } = new URL(seen[0]!.url);
    expect(searchParams.get('state')).toBe('down,degraded');
    expect(searchParams.get('q')).toBe('a&b');
  });

  it('leaves an empty filter out, which the API would refuse', async () => {
    const { api, seen } = liveApiAnswering(200, {
      items: [],
      next_cursor: null,
    });

    await api.listMonitors({ states: [], search: '' });

    const { searchParams } = new URL(seen[0]!.url);
    expect(searchParams.has('state')).toBe(false);
    expect(searchParams.has('q')).toBe(false);
  });

  it('reads a total when the API sends one', async () => {
    const { api } = liveApiAnswering(200, {
      items: [],
      next_cursor: null,
      total: 41,
      total_is_lower_bound: false,
    });

    const page = await api.listMonitors();

    expect(page.total).toBe(41);
  });

  it('reads one monitor by its encoded id', async () => {
    const { api, seen } = liveApiAnswering(200, monitor);

    await expect(api.getMonitor('mon/1')).resolves.toEqual(monitor);
    expect(new URL(seen[0]!.url).pathname).toBe('/v1/monitors/mon%2F1');
  });

  it('refuses a body that does not match the schema', async () => {
    const { api } = liveApiAnswering(200, {
      items: [{ monitor_id: 'm1' }],
    });

    await expect(api.listMonitors()).rejects.toBeInstanceOf(
      ApiResponseValidationError
    );
  });

  it('surfaces an API error with its status', async () => {
    const { api } = liveApiAnswering(404, {
      success: false,
      status: 404,
      error_code: 'NOT_FOUND',
      message: 'Monitor not found.',
      request_id: 'r1',
    });

    const failure = await api
      .getMonitor('missing')
      .catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toHaveProperty('status', 404);
  });
});
