import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { createHttp } from './http';

/** One canned response. */
interface Answer {
  readonly status: number;
  readonly body: unknown;
}

/**
 * Builds the dashboard's client over a gateway that refuses the first token.
 *
 * @param refusal - The answer to a request carrying the expired token.
 * @returns The client, the tokens each request carried and the refresh count.
 */
function httpRefusingTheFirstToken(refusal: Answer) {
  const sent: (string | null)[] = [];
  let token = 'expired';
  let refreshes = 0;
  const fetchStub: typeof fetch = (_input, init) => {
    const authorization = new Headers(init?.headers).get('authorization');
    sent.push(authorization);
    const { status, body } =
      authorization === 'Bearer fresh'
        ? { status: 200, body: { items: [] } }
        : refusal;
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      })
    );
  };
  const http = createHttp({
    baseUrl: 'https://api.example.test',
    fetch: fetchStub,
    retries: 0,
    probePath: null,
    auth: {
      getAccessToken: () => token,
      refresh: () => {
        refreshes += 1;
        token = 'fresh';
        return Promise.resolve(token);
      },
    },
  });
  return { http, sent, refreshes: () => refreshes };
}

describe('createHttp', () => {
  it.each([
    ['403', { status: 403, body: { message: 'Forbidden' } }],
    ['401', { status: 401, body: { message: 'Unauthorized' } }],
  ])(
    'refreshes once and replays when the gateway answers %s',
    async (_name, refusal) => {
      const { http, sent, refreshes } = httpRefusingTheFirstToken(refusal);

      const response = await http.get('/v1/monitors');

      expect(response.data).toEqual({ items: [] });
      expect(refreshes()).toBe(1);
      expect(sent).toEqual(['Bearer expired', 'Bearer fresh']);
    }
  );

  it("never replays the API's own 403", async () => {
    const { http, sent, refreshes } = httpRefusingTheFirstToken({
      status: 403,
      body: {
        success: false,
        status: 403,
        message: 'Only an owner may do this.',
        error_code: 'OWNER_REQUIRED',
        request_id: 'r1',
      },
    });

    const error: unknown = await http
      .get('/v1/api-keys')
      .catch((reason: unknown) => reason);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 403 });
    expect(refreshes()).toBe(0);
    expect(sent).toEqual(['Bearer expired']);
  });
});
