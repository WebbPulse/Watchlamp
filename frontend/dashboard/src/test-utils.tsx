import { render, type RenderResult } from '@testing-library/react';
import type { AuthClient } from '@webbpulse/auth';
import { createStubAuthClient } from '@webbpulse/auth/testing';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';

import type { AlertsApi } from './alerts/api';
import type { WatchlampApi } from './api/client';
import type { StatusPagesApi } from './api/statusPages';
import { App } from './App';
import type { MaintenanceApi } from './maintenance/api';
import type { MonitorChangesApi } from './monitors/api';
import type { ChecksApi } from './monitors/checks/api';

/** The API origin the tests bind the dashboard to. */
export const TEST_API_BASE_URL = 'https://api.example.test';

/** A maintenance client that refuses every call, for tests of other pages. */
export const unusedMaintenanceApi: MaintenanceApi = {
  list: () => Promise.reject(new Error('not used')),
  schedule: () => Promise.reject(new Error('not used')),
  get: () => Promise.reject(new Error('not used')),
  update: () => Promise.reject(new Error('not used')),
  cancel: () => Promise.reject(new Error('not used')),
};

/** A client that refuses every monitor change, for tests that make none. */
export const unusedMonitorChangesApi: MonitorChangesApi = {
  create: () => Promise.reject(new Error('not used')),
  update: () => Promise.reject(new Error('not used')),
  remove: () => Promise.reject(new Error('not used')),
};

/** A checks client that refuses every call, for tests of other pages. */
export const unusedChecksApi: ChecksApi = {
  list: () => Promise.reject(new Error('not used')),
  uptime: () => Promise.reject(new Error('not used')),
};

/**
 * Renders the whole dashboard at one path with the given client, signed in
 * unless another session is given.
 *
 * @param api - The client the pages read through.
 * @param path - The path to open.
 * @param auth - The session.
 * @param reloadPage - Stands in for the browser's page reload.
 * @returns The render result.
 */
export function renderDashboard(
  api: WatchlampApi,
  path = '/',
  auth: AuthClient<unknown> = signedInStub(),
  reloadPage?: () => void
): RenderResult {
  return render(dashboardAt(api, path, auth, reloadPage));
}

/**
 * The whole dashboard at one path with the given client, unrendered,
 * signed in unless another session is given.
 *
 * @param api - The client the pages read through.
 * @param path - The path to open.
 * @param auth - The session.
 * @param reloadPage - Stands in for the browser's page reload.
 * @returns The element.
 */
export function dashboardAt(
  api: WatchlampApi,
  path = '/',
  auth: AuthClient<unknown> = signedInStub(),
  reloadPage?: () => void
): ReactElement {
  return (
    <MemoryRouter initialEntries={[path]}>
      <App
        api={api}
        auth={auth}
        apiBaseUrl={TEST_API_BASE_URL}
        {...(reloadPage === undefined ? {} : { reloadPage })}
      />
    </MemoryRouter>
  );
}

/**
 * A status pages client that refuses every call, for tests of other pages.
 *
 * @returns The client.
 */
export function unreadStatusPages(): StatusPagesApi {
  return {
    list: () => Promise.reject(new Error('not used')),
    get: () => Promise.reject(new Error('not used')),
    update: () => Promise.reject(new Error('not used')),
  };
}

/**
 * A session that is signed in and sends no request. The API names no user, so
 * neither does the stub.
 *
 * @returns The auth client.
 */
function signedInStub(): AuthClient<unknown> {
  return createStubAuthClient<unknown>({ user: null });
}

/**
 * An alerts client that refuses every call, for tests of the other pages.
 *
 * @returns The client.
 */
export function unreadAlertsApi(): AlertsApi {
  const refuse = () => Promise.reject(new Error('not used'));
  return {
    listChannels: refuse,
    createChannel: refuse,
    getChannel: refuse,
    updateChannel: refuse,
    deleteChannel: refuse,
    resendConfirmation: refuse,
  };
}
