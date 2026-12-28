import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { fixtureIncidents } from '../fixtures/fixtureIncidents';
import { createLiveIncidentsApi } from './api';

/**
 * Builds a live incidents client over a fetch that answers every request with
 * one body.
 *
 * @param body - The JSON body to answer with.
 * @returns The client, the URLs it asked for and the bodies it sent.
 */
function liveApiAnswering(body: unknown) {
  const urls: URL[] = [];
  const sent: unknown[] = [];
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    retries: 0,
    probePath: null,
    shareReads: false,
    fetch: (input, init) => {
      if (typeof init?.body === 'string') {
        sent.push(JSON.parse(init.body));
      }
      urls.push(new URL(input instanceof Request ? input.url : input));
      return Promise.resolve(Response.json(body));
    },
  });
  return { api: createLiveIncidentsApi(http), urls, sent };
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

  it('reads one incident by its escaped ID', async () => {
    const [incident] = fixtureIncidents();
    const { api, urls } = liveApiAnswering(incident);

    await expect(api.get('inc/1')).resolves.toEqual(incident);
    expect(urls[0]?.pathname).toBe('/v1/incidents/inc%2F1');
  });

  it('lists an incident’s updates from the cursor', async () => {
    const { api, urls } = liveApiAnswering({ items: [], next_cursor: null });

    await api.updates('inc_1', { cursor: 'c1' });

    expect(urls[0]?.pathname).toBe('/v1/incidents/inc_1/updates');
    expect(urls[0]?.searchParams.get('cursor')).toBe('c1');
  });

  it('posts an update against its version', async () => {
    const [incident] = fixtureIncidents();
    const update = {
      update_id: 'upd_1',
      incident_id: 'inc_1',
      org_id: 'org_1',
      status: 'identified',
      body: 'Found it.',
      posted_at: '2026-12-27T00:00:00Z',
    };
    const { api, urls, sent } = liveApiAnswering({ ...update, incident });
    const body = {
      status: 'identified',
      body: 'Found it.',
      version: 3,
    } as const;

    const posted = await api.postUpdate('inc_1', body);

    expect(posted).toEqual({ ...update, incident });
    expect(urls[0]?.pathname).toBe('/v1/incidents/inc_1/updates');
    expect(sent).toEqual([body]);
  });

  it('declares an incident', async () => {
    const [incident] = fixtureIncidents();
    const update = {
      update_id: 'upd_1',
      incident_id: 'inc_1',
      org_id: 'org_1',
      status: 'investigating',
      body: 'Looking.',
      posted_at: '2026-12-27T00:00:00Z',
    };
    const { api, urls, sent } = liveApiAnswering({ ...update, incident });
    const body = {
      title: 'Sign-in fails',
      severity: 'error',
      status: 'investigating',
      body: 'Looking.',
      components: ['mon_auth'],
    } as const;

    await api.declare({ ...body, components: [...body.components] });

    expect(urls[0]?.pathname).toBe('/v1/incidents');
    expect(sent).toEqual([body]);
  });
});
