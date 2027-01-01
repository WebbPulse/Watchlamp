import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import type { Monitor } from '../api/schemas';
import { fixtureMonitors } from '../fixtures/fixtureApi';
import { createLiveMonitorChangesApi } from './api';

const MONITOR = fixtureMonitors()[0] as Monitor;

/**
 * Builds a live client over a fetch with one canned answer.
 *
 * @param status - The status to answer with.
 * @param body - The JSON body, or null for none.
 * @returns The client and the requests it sent.
 */
function apiAnswering(status: number, body: unknown) {
  const seen: { path: string; method: string; body: unknown }[] = [];
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    retries: 0,
    probePath: null,
    shareReads: false,
    fetch: async (input, init) => {
      const request = new Request(input, init);
      const text = await request.text();
      seen.push({
        path: new URL(request.url).pathname,
        method: request.method,
        body: text === '' ? null : (JSON.parse(text) as unknown),
      });
      return new Response(body === null ? null : JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      });
    },
  });
  return { api: createLiveMonitorChangesApi(http), seen };
}

describe('createLiveMonitorChangesApi', () => {
  it('creates a monitor', async () => {
    const { api, seen } = apiAnswering(201, MONITOR);
    const body = { name: 'API', check: { url: 'https://example.com/' } };

    await expect(api.create(body)).resolves.toEqual(MONITOR);

    expect(seen).toEqual([{ path: '/v1/monitors', method: 'POST', body }]);
  });

  it('changes a monitor with the version it was based on', async () => {
    const { api, seen } = apiAnswering(200, MONITOR);

    await api.update('a/b', { version: 4, paused: true });

    expect(seen).toEqual([
      {
        path: '/v1/monitors/a%2Fb',
        method: 'PATCH',
        body: { version: 4, paused: true },
      },
    ]);
  });

  it('deletes a monitor', async () => {
    const { api, seen } = apiAnswering(204, null);

    await api.remove('mon_1');

    expect(seen).toEqual([
      { path: '/v1/monitors/mon_1', method: 'DELETE', body: null },
    ]);
  });
});
