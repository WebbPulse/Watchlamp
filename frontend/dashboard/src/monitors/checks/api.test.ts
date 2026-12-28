import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { createLiveChecksApi } from './api';

/**
 * A live client whose every request answers with one body, recording the URLs.
 *
 * @param body - The JSON answered.
 * @returns The client and the URLs requested.
 */
function answering(body: unknown) {
  const urls: URL[] = [];
  const api = createLiveChecksApi(
    createApiClient({
      baseUrl: 'https://api.example.com',
      fetch: (input) => {
        urls.push(new URL(input instanceof Request ? input.url : input));
        return Promise.resolve(Response.json(body));
      },
    })
  );
  return { api, urls };
}

describe('createLiveChecksApi', () => {
  it('asks for a filtered page after a cursor', async () => {
    const { api, urls } = answering({ items: [], next_cursor: 'next' });

    const page = await api.list('mon/1', {
      outcome: 'down',
      region: 'us-east-1',
      cursor: 'here',
      limit: 50,
    });

    expect(page.next_cursor).toBe('next');
    expect(urls[0]?.pathname).toBe('/v1/monitors/mon%2F1/results');
    expect(Object.fromEntries(urls[0]!.searchParams)).toEqual({
      outcome: 'down',
      region: 'us-east-1',
      cursor: 'here',
      limit: '50',
    });
  });

  it('leaves out the total when it is not wanted', async () => {
    const { api, urls } = answering({ items: [] });

    await api.list('mon_1', { includeTotal: false });

    expect(urls[0]?.search).toBe('?include_total=false');
  });

  it('reads 90 days of uptime', async () => {
    const { api, urls } = answering({ days: [] });

    await expect(api.uptime('mon_1')).resolves.toEqual({ days: [] });
    expect(urls[0]?.pathname).toBe('/v1/monitors/mon_1/uptime');
    expect(urls[0]?.search).toBe('?days=90');
  });
});
