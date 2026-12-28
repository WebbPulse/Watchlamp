import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { fixtureIncidents } from '../fixtures/fixtureIncidents';
import { createLiveIncidentsApi } from './api';

/**
 * Builds a live incidents client over a fetch that answers every request with
 * one body.
 *
 * @param body - The JSON body to answer with.
 * @returns The client and the URLs it asked for.
 */
function liveApiAnswering(body: unknown) {
  const urls: URL[] = [];
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    retries: 0,
    probePath: null,
    shareReads: false,
    fetch: (input) => {
      urls.push(new URL(input instanceof Request ? input.url : input));
      return Promise.resolve(Response.json(body));
    },
  });
  return { api: createLiveIncidentsApi(http), urls };
}

describe('createLiveIncidentsApi', () => {
  it('lists one state from the cursor and keeps the total', async () => {
    const [incident] = fixtureIncidents();
    const { api, urls } = liveApiAnswering({
      items: [incident],
      next_cursor: 'c2',
      total: 7,
    });

    const page = await api.list({ state: 'resolved', cursor: 'c1' });

    expect(page).toEqual({
      items: [incident],
      next_cursor: 'c2',
      total: 7,
      total_is_lower_bound: false,
    });
    expect(urls[0]?.pathname).toBe('/v1/incidents');
    expect(Object.fromEntries(urls[0]?.searchParams ?? [])).toEqual({
      state: 'resolved',
      limit: '25',
      cursor: 'c1',
    });
  });
});
