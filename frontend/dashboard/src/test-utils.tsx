import { render, type RenderResult } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import type { WatchlampApi } from './api/client';
import { App } from './App';

/** The API origin the tests bind the dashboard to. */
export const TEST_API_BASE_URL = 'https://api.example.test';

/**
 * Renders the whole dashboard at one path with the given client.
 *
 * @param api - The client the pages read through.
 * @param path - The path to open.
 * @returns The render result.
 */
export function renderDashboard(api: WatchlampApi, path = '/'): RenderResult {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App api={api} apiBaseUrl={TEST_API_BASE_URL} />
    </MemoryRouter>
  );
}
