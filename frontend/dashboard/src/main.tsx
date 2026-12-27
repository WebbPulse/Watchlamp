/**
 * Browser entry point: paints the stored theme, builds the data source this
 * build was made for and mounts the dashboard.
 */

import { createApiClient } from '@webbpulse/api-client';
import '@webbpulse/ui/styles.css';
import './theme.css';
import './app.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';

import type { WatchlampApi } from './api/client';
import { createLiveApi } from './api/client';
import { App } from './App';
import { readApiBaseUrl, readDataSource } from './config';
import { themeStore } from './theme';

/**
 * Builds the data source the build names. Fixture data is compiled in only when
 * the build is made with `VITE_DATA_SOURCE=fixture`, so a live build carries
 * none of it. A live build has no tenant session yet, since
 * dashboard sign-in has not landed, so it sends no tenant request.
 *
 * @param apiBaseUrl - The API origin.
 * @returns The client every page reads through.
 */
async function buildApi(apiBaseUrl: string): Promise<WatchlampApi> {
  const source = readDataSource(import.meta.env);
  if (import.meta.env.VITE_DATA_SOURCE === 'fixture' && source === 'fixture') {
    const { createFixtureApi, fixtureScenarioFrom } =
      await import('./fixtures/fixtureApi');
    return createFixtureApi({
      scenario: fixtureScenarioFrom(window.location.search),
    });
  }
  return createLiveApi({
    http: createApiClient({ baseUrl: apiBaseUrl, probePath: '/health' }),
    signedIn: false,
  });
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
  const api = await buildApi(apiBaseUrl);
  createRoot(root).render(
    <StrictMode>
      <BrowserRouter>
        <App api={api} apiBaseUrl={apiBaseUrl} />
      </BrowserRouter>
    </StrictMode>
  );
}

void start();
