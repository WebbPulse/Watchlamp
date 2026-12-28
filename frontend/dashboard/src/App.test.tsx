import { fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { createFixtureApi } from './fixtures/fixtureApi';
import { NAV_ITEMS } from './navigation';
import {
  renderDashboard,
  TEST_API_BASE_URL,
  unreadStatusPages,
  unusedIncidentsApi,
  unusedMaintenanceApi,
  unusedMonitorChangesApi,
  unreadAlertsApi,
} from './test-utils';
import type { WatchlampApi } from './api/client';

/**
 * A live-shaped client that refuses every read, for tests of the frame alone.
 *
 * @returns The client.
 */
function unreadApi(): WatchlampApi {
  return {
    source: 'live',
    statusPages: unreadStatusPages(),
    maintenance: unusedMaintenanceApi,
    monitorChanges: unusedMonitorChangesApi,
    incidents: unusedIncidentsApi,
    alerts: unreadAlertsApi(),
    listMonitors: () => Promise.reject(new Error('not used')),
    getMonitor: () => Promise.reject(new Error('not used')),
  };
}

describe('App frame', () => {
  it('renders the shell the deployed journey checks, bound to its API', () => {
    renderDashboard(unreadApi());

    const shell = screen.getByTestId('page-dashboard');
    expect(shell).toHaveAttribute('data-api-base-url', TEST_API_BASE_URL);
    expect(
      screen.getByRole('link', { name: 'Watchlamp home' })
    ).toBeInTheDocument();
  });

  it('links every section from the primary navigation', () => {
    renderDashboard(unreadApi());

    const nav = screen.getByRole('navigation', { name: 'Primary' });
    expect(
      within(nav)
        .getAllByRole('link')
        .map((link) => link.textContent)
    ).toEqual(NAV_ITEMS.map((item) => item.label));
  });

  it('opens the monitors section from the root', () => {
    renderDashboard(unreadApi(), '/');

    expect(
      within(screen.getByRole('navigation', { name: 'Primary' })).getByRole(
        'link',
        { name: 'Monitors' }
      )
    ).toHaveAttribute('aria-current', 'page');
  });

  it('marks a section that is not built yet as coming soon', () => {
    renderDashboard(unreadApi(), '/settings');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Settings' })
    ).toBeInTheDocument();
    expect(screen.getByText('Coming soon')).toBeInTheDocument();
  });

  it('shows a not-found page for an unknown path', () => {
    renderDashboard(unreadApi(), '/nowhere');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Page not found' })
    ).toBeInTheDocument();
  });

  it('does not mark live data as fixture data', () => {
    renderDashboard(unreadApi());

    expect(screen.queryByText(/fixture data/i)).not.toBeInTheDocument();
  });

  it('marks fixture data on the page', () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/settings');

    expect(screen.getByTestId('fixture-badge')).toHaveTextContent(
      'Fixture data'
    );
    expect(screen.getByRole('note')).toHaveTextContent(/fixture data/i);
  });

  it('folds the navigation into a menu that opens and closes', () => {
    renderDashboard(unreadApi());

    const button = screen.getByRole('button', { name: 'Menu' });
    expect(button).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(screen.getByRole('link', { name: 'Settings' }));
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(
      screen.getByRole('heading', { level: 1, name: 'Settings' })
    ).toBeInTheDocument();
  });

  it('offers a theme toggle', () => {
    renderDashboard(unreadApi());

    expect(screen.getByRole('button', { name: /theme/i })).toBeInTheDocument();
  });
});
