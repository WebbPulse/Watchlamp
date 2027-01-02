import { createApiClient } from '@webbpulse/api-client';
import {
  jsonResponse,
  mockFetch,
  stubAuthClient,
  unauthorizedResponse,
  type MockFetch,
  type RouteTable,
} from '@webbpulse/auth/testing';

import { createLiveApi } from '../api/client';
import { renderDashboard, TEST_API_BASE_URL } from '../test-utils';

/**
 * Opens the whole dashboard signed out, over a stubbed network.
 *
 * @param path - The path to open.
 * @param routes - What each route answers, besides the refused session.
 * @returns The network double.
 */
export function openSignedOut(path: string, routes: RouteTable): MockFetch {
  const network = mockFetch(
    { 'POST /api/auth/refresh': () => unauthorizedResponse(), ...routes },
    { baseUrl: TEST_API_BASE_URL }
  );
  const auth = stubAuthClient({
    baseUrl: TEST_API_BASE_URL,
    fetch: network.fetch,
  });
  const http = createApiClient({
    baseUrl: TEST_API_BASE_URL,
    auth,
    fetch: network.fetch,
    retries: 0,
    probePath: null,
    shareReads: false,
  });
  renderDashboard(createLiveApi({ http }), path, auth);
  return network;
}

/**
 * An answer in the API's error envelope.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns A route handler giving that answer.
 */
export function refusal(status: number, code: string): () => Response {
  return () =>
    jsonResponse(
      { success: false, status, error_code: code, message: 'x' },
      status
    );
}
