import { createApiClient } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { createLiveAlertsApi } from './api';
import { fixtureChannels } from './fixtureAlerts';

/** One request the fake fetch saw. */
interface SeenRequest {
  readonly path: string;
  readonly method: string;
  readonly body: unknown;
}

/**
 * Builds a live alerts client over a fetch that answers every request alike.
 *
 * @param status - The status to answer with.
 * @param body - The JSON body to answer with, or null for none.
 * @returns The client and the requests it sent.
 */
function liveAlertsAnswering(status: number, body: unknown) {
  const seen: SeenRequest[] = [];
  const fetchStub: typeof fetch = async (input, init) => {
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
  };
  const http = createApiClient({
    baseUrl: 'https://api.example.test',
    fetch: fetchStub,
    retries: 0,
    probePath: null,
    shareReads: false,
  });
  return { alerts: createLiveAlertsApi(http), seen };
}

const [emailChannel, webhookChannel] = fixtureChannels();

describe('createLiveAlertsApi', () => {
  it('keeps recipient states on email channels only', async () => {
    const { alerts } = liveAlertsAnswering(200, {
      items: [emailChannel, webhookChannel],
    });

    const { items } = await alerts.listChannels();

    expect(items).toEqual([emailChannel, webhookChannel]);
    expect(items[0]).toHaveProperty('recipient_status');
    expect(items[1]).not.toHaveProperty('recipient_status');
  });

  it('patches only the fields that change', async () => {
    const { alerts, seen } = liveAlertsAnswering(200, webhookChannel);

    await alerts.updateChannel('snk/1', { version: 4, enabled: true });

    expect(seen).toEqual([
      {
        path: '/v1/alert-sinks/snk%2F1',
        method: 'PATCH',
        body: { version: 4, enabled: true },
      },
    ]);
  });

  it('deletes a channel answered with no body', async () => {
    const { alerts, seen } = liveAlertsAnswering(204, null);

    await expect(alerts.deleteChannel('snk_1')).resolves.toBeUndefined();
    expect(seen[0]).toMatchObject({
      path: '/v1/alert-sinks/snk_1',
      method: 'DELETE',
    });
  });
});
