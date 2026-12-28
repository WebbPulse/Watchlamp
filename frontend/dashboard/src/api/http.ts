/** The HTTP client every live dashboard read and write goes through. */

import {
  createApiClient,
  type ApiClient,
  type ApiClientOptions,
} from '@webbpulse/api-client';

/** What the dashboard's HTTP client is built from. */
export type HttpOptions = Pick<
  ApiClientOptions,
  'baseUrl' | 'auth' | 'fetch' | 'retries' | 'probePath'
>;

/**
 * Builds the client that carries the session's access token. The gateway's
 * authorizer answers an expired token with a bare 403, so that denial is read
 * as a 401, which is answered with one refresh and one replay. A 403 from the
 * API itself keeps its error code and is never replayed.
 *
 * @param options - The API origin and the session.
 * @returns The client.
 */
export function createHttp(options: HttpOptions): ApiClient {
  return createApiClient({
    probePath: '/health',
    ...options,
    treatGatewayDenialAsUnauthorized: true,
  });
}
