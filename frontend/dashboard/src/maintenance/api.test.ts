import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { FIXTURE_WINDOW } from '../fixtures/fixtureMaintenance';
import { createLiveMaintenanceApi } from './api';

/** One request the fake fetch saw. */
interface SeenRequest {
  readonly path: string;
  readonly method: string | undefined;
  readonly body: unknown;
}

/**
 * Builds a live maintenance client over a fetch with one canned answer.
 *
 * @param status - The status to answer with.
 * @param body - The JSON body, or null for none.
 * @returns The client and the requests it sent.
 */
function apiAnswering(status: number, body: unknown) {
  const seen: SeenRequest[] = [];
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
  return { api: createLiveMaintenanceApi(http), seen };
}

describe('createLiveMaintenanceApi', () => {
  it('schedules a window', async () => {
    const { api, seen } = apiAnswering(201, FIXTURE_WINDOW);
    const body = {
      title: 'Upgrade',
      description: '',
      starts_at: '2027-01-05T22:00:00.000Z',
      ends_at: '2027-01-05T23:00:00.000Z',
      components: ['mon_1'],
    };

    await expect(api.schedule(body)).resolves.toEqual(FIXTURE_WINDOW);
    expect(seen).toEqual([{ path: '/v1/maintenance', method: 'POST', body }]);
  });

  it('reads a window by its escaped ID', async () => {
    const { api, seen } = apiAnswering(200, FIXTURE_WINDOW);

    await api.get('a/b');

    expect(seen).toEqual([
      { path: '/v1/maintenance/a%2Fb', method: 'GET', body: null },
    ]);
  });

  it('changes a window with the version it was based on', async () => {
    const { api, seen } = apiAnswering(200, FIXTURE_WINDOW);

    await api.update('mnt_1', { version: 3, title: 'Renamed' });

    expect(seen).toEqual([
      {
        path: '/v1/maintenance/mnt_1',
        method: 'PATCH',
        body: { version: 3, title: 'Renamed' },
      },
    ]);
  });

  it('cancels a window', async () => {
    const { api, seen } = apiAnswering(204, null);

    await expect(api.cancel('mnt_1')).resolves.toBeUndefined();
    expect(seen).toEqual([
      { path: '/v1/maintenance/mnt_1', method: 'DELETE', body: null },
    ]);
  });
});
