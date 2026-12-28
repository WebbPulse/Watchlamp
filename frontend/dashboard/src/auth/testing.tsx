import { render } from '@testing-library/react';
import { createApiClient } from '@webbpulse/api-client';
import type { AuthClient } from '@webbpulse/auth';
import {
  jsonResponse,
  mockFetch,
  stubAuthClient,
  unauthorizedResponse,
  type MockFetch,
  type RouteTable,
} from '@webbpulse/auth/testing';
import { StrictMode } from 'react';
import { BrowserRouter } from 'react-router-dom';

import { createLiveApi, type WatchlampApi } from '../api/client';
import { App } from '../App';
import { renderDashboard, TEST_API_BASE_URL } from '../test-utils';

/** A signed-out dashboard's clients and the network they share. */
interface SignedOutClients {
  /** The client the pages read through. */
  readonly api: WatchlampApi;
  /** The session, refused by the network. */
  readonly auth: AuthClient<unknown>;
  /** The network double. */
  readonly network: MockFetch;
}

/**
 * Opens the whole dashboard signed out, over a stubbed network.
 *
 * @param path - The path to open.
 * @param routes - What each route answers, besides the refused session.
 * @returns The network double.
 */
export function openSignedOut(path: string, routes: RouteTable): MockFetch {
  const { api, auth, network } = signedOutClients(routes);
  renderDashboard(api, path, auth);
  return network;
}

/**
 * Opens the whole dashboard signed out on the window's own address, mounted as
 * the browser entry point mounts it.
 *
 * @param path - The path to open.
 * @param routes - What each route answers, besides the refused session.
 * @returns The network double.
 */
export function openInBrowser(path: string, routes: RouteTable): MockFetch {
  const { api, auth, network } = signedOutClients(routes);
  window.history.pushState(null, '', path);
  render(
    <StrictMode>
      <BrowserRouter>
        <App api={api} auth={auth} apiBaseUrl={TEST_API_BASE_URL} />
      </BrowserRouter>
    </StrictMode>
  );
  return network;
}

/**
 * Builds signed-out clients over a stubbed network.
 *
 * @param routes - What each route answers, besides the refused session.
 * @returns The clients and the network double.
 */
function signedOutClients(routes: RouteTable): SignedOutClients {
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
  return { api: createLiveApi({ http }), auth, network };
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
