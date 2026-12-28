/**
 * Browser entry point: paints the stored theme, builds the session and
 * data source this build was made for and mounts the dashboard.
 */

import { createApiClient } from '@webbpulse/api-client';
import { createAuthClient, type AuthClient } from '@webbpulse/auth';
import '@webbpulse/ui/styles.css';
import '../../brand/fonts.css';
import '../../brand/theme.css';
import './app.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';

import type { WatchlampApi } from './api/client';
import { createLiveApi } from './api/client';
import { App } from './App';
import { readApiBaseUrl, readDataSource } from './config';
import { themeStore } from './theme';

/** The clients the dashboard runs on. */
interface Clients {
  /** The client every page reads through. */
  readonly api: WatchlampApi;
  /** The session those reads carry. */
  readonly auth: AuthClient<unknown>;
}

/**
 * Builds the session and the data source the build names. Fixtures are
 * compiled in only when the build is made with `VITE_DATA_SOURCE=fixture`, so
 * a live build carries none of them. In a live build every read carries the
 * session's access token, which is held in memory only, and a 401 is answered
 * with one refresh and one replay.
 *
 * @param apiBaseUrl - The API origin.
 * @returns The clients.
 */
async function buildClients(apiBaseUrl: string): Promise<Clients> {
  const source = readDataSource(import.meta.env);
  if (import.meta.env.VITE_DATA_SOURCE === 'fixture' && source === 'fixture') {
    const [
      { createFixtureApi, fixtureScenarioFrom },
      { createFixtureAuth, fixtureSignedInFrom },
    ] = await Promise.all([
      import('./fixtures/fixtureApi'),
      import('./fixtures/fixtureAuth'),
    ]);
    const { search } = window.location;
    return {
      api: createFixtureApi({ scenario: fixtureScenarioFrom(search) }),
      auth: createFixtureAuth({ signedIn: fixtureSignedInFrom(search) }),
    };
  }
  const auth = createAuthClient({ baseUrl: apiBaseUrl });
  const http = createApiClient({
    baseUrl: apiBaseUrl,
    auth,
    probePath: '/health',
  });
  return { api: createLiveApi({ http }), auth };
}

/**
 * Mounts the dashboard into `#root`.
 *
 * @throws Error When `#root` is missing from the page.
 */
async function start(): Promise<void> {
  const root = document.getElementById('root');
  if (root === null) {
    throw new Error('The #root element is missing from index.html.');
  }
  themeStore.apply();
  const apiBaseUrl = readApiBaseUrl(import.meta.env);
  const { api, auth } = await buildClients(apiBaseUrl);
  createRoot(root).render(
    <StrictMode>
      <BrowserRouter>
        <App api={api} auth={auth} apiBaseUrl={apiBaseUrl} />
      </BrowserRouter>
    </StrictMode>
  );
}

void start();
