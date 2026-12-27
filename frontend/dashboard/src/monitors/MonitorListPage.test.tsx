import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { fireEvent, screen, within } from '@testing-library/react';
import {
  createPendingGate,
  expectNoPlaceholderWhilePending,
} from '@webbpulse/vitest-config/pending';
import { afterEach, describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../api/client';
import type { Monitor, MonitorPage } from '../api/schemas';
import { createFixtureApi, fixtureMonitors } from '../fixtures/fixtureApi';
import { dashboardAt, renderDashboard } from '../test-utils';
import { describeCount } from './display';

afterEach(() => {
  clearPolledQueryCache();
});

/**
 * A signed-in client whose list answers with the given pages in turn.
 *
 * @param pages - The pages to answer with, in order.
 * @returns The client and the cursors it was asked for.
 */
function apiAnswering(pages: readonly MonitorPage[]) {
  const cursors: (string | undefined)[] = [];
  const api: WatchlampApi = {
    source: 'live',
    signedIn: true,
    listMonitors: (options) => {
      cursors.push(options?.cursor);
      const page = pages[cursors.length - 1];
      return page === undefined
        ? Promise.reject(new Error('no more pages'))
        : Promise.resolve(page);
    },
    getMonitor: () => Promise.reject(new Error('not used')),
  };
  return { api, cursors };
}

/**
 * Finds the fixture monitor with the given name.
 *
 * @param name - The monitor's name.
 * @returns The monitor.
 */
function fixture(name: string): Monitor {
  const found = fixtureMonitors().find((monitor) => monitor.name === name);
  if (found === undefined) {
    throw new Error(`No fixture monitor named ${name}`);
  }
  return found;
}

/**
 * Finds the table row holding the named monitor.
 *
 * @param name - The monitor's name.
 * @returns The row.
 */
async function rowFor(name: string): Promise<HTMLElement> {
  const link = await screen.findByRole('link', { name });
  const row = link.closest('tr');
  if (row === null) {
    throw new Error(`${name} is not in a row`);
  }
  return row;
}

describe('MonitorListPage', () => {
  it('shows each monitor with its target, state and interval', async () => {
    const checkout = fixture('Checkout API');
    const { api } = apiAnswering([{ items: [checkout], next_cursor: null }]);
    renderDashboard(api, '/monitors');

    const row = within(await rowFor('Checkout API'));
    expect(row.getByText('Up')).toBeInTheDocument();
    expect(
      row.getByText(checkout.check.url, { exact: false })
    ).toBeInTheDocument();
    expect(row.getByText('30s')).toBeInTheDocument();
  });

  it('leaves out the last-check column while the API reports no check times', async () => {
    const { api } = apiAnswering([
      { items: [fixture('Checkout API')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    await rowFor('Checkout API');
    expect(
      screen.queryByRole('columnheader', { name: 'Last check' })
    ).not.toBeInTheDocument();
    expect(screen.queryByText('Not reported')).not.toBeInTheDocument();
  });

  it('shows the last-check column once the API reports a check time', async () => {
    const checked = {
      ...fixture('Checkout API'),
      last_checked_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    };
    const { api } = apiAnswering([
      { items: [checked, fixture('EU edge (new)')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    const row = within(await rowFor('Checkout API'));
    expect(
      screen.getByRole('columnheader', { name: 'Last check' })
    ).toBeInTheDocument();
    expect(row.getByText('5 minutes ago')).toBeInTheDocument();
    expect(
      within(await rowFor('EU edge (new)')).getAllByText('No checks yet')
    ).not.toHaveLength(0);
  });

  it('says a monitor with no check has none, and invents no state', async () => {
    const { api } = apiAnswering([
      { items: [fixture('EU edge (new)')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    const row = within(await rowFor('EU edge (new)'));
    expect(row.getByText('No checks yet')).toBeInTheDocument();
    expect(row.queryByText('Unknown')).not.toBeInTheDocument();
    expect(row.queryByText('Up')).not.toBeInTheDocument();
  });

  it('reads a paused monitor as paused', async () => {
    const { api } = apiAnswering([
      { items: [fixture('Legacy admin')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    expect(
      within(await rowFor('Legacy admin')).getByText('Paused')
    ).toBeInTheDocument();
  });

  it('loads the next page by cursor and shows the count without calling it a total', async () => {
    const [first, second] = fixtureMonitors();
    const { api, cursors } = apiAnswering([
      { items: [first!], next_cursor: 'page-2' },
      { items: [second!], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    expect(await screen.findByTestId('monitor-count')).toHaveTextContent(
      '1 shown, more to load'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));

    await rowFor(second!.name);
    expect(cursors).toEqual([undefined, 'page-2']);
    expect(screen.getByTestId('monitor-count')).toHaveTextContent('2 shown');
    expect(
      screen.queryByRole('button', { name: 'Load more monitors' })
    ).not.toBeInTheDocument();
  });

  it('shows the total when the API reports one', async () => {
    const { api } = apiAnswering([
      {
        items: [fixture('Docs')],
        next_cursor: 'next',
        total: 41,
        total_is_lower_bound: false,
      },
    ]);
    renderDashboard(api, '/monitors');

    expect(await screen.findByTestId('monitor-count')).toHaveTextContent(
      '41 monitors'
    );
  });

  it('shows the empty state when there are no monitors', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'empty', delayMs: 0 }),
      '/monitors'
    );

    expect(await screen.findByText('No monitors yet')).toBeInTheDocument();
  });

  it('shows the error with a retry when the list fails', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'error', delayMs: 0 }),
      '/monitors'
    );

    expect(await screen.findByTestId('state-error')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('shows placeholder rows and no empty-value text while loading', async () => {
    const gate = createPendingGate<MonitorPage>();
    const api: WatchlampApi = {
      source: 'live',
      signedIn: true,
      listMonitors: () => gate.promise,
      getMonitor: () => Promise.reject(new Error('not used')),
    };
    await expectNoPlaceholderWhilePending(dashboardAt(api, '/monitors'), {
      pending: gate,
      extraText: ['No checks yet', 'Not reported'],
    });

    expect(screen.getByTestId('state-loading')).toBeInTheDocument();
  });

  it('sends no request and says why when there is no session', () => {
    const { api, cursors } = apiAnswering([]);
    renderDashboard({ ...api, signedIn: false }, '/monitors');

    expect(
      screen.getByText('Sign in to see your monitors')
    ).toBeInTheDocument();
    expect(cursors).toEqual([]);
  });
});

describe('describeCount', () => {
  it('calls a reported total a total and a loaded count only shown', () => {
    expect(describeCount(25, true, null)).toBe('25 shown, more to load');
    expect(describeCount(3, false, null)).toBe('3 shown');
    expect(describeCount(25, true, { total: 1, isLowerBound: false })).toBe(
      '1 monitor'
    );
  });
});
