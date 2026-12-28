import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { formatDateTime } from '@webbpulse/app-shell/time';
import {
  createPendingGate,
  expectNoPlaceholderWhilePending,
} from '@webbpulse/vitest-config/pending';
import { describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../api/client';
import type { Monitor, MonitorPage } from '../api/schemas';
import { createFixtureApi, fixtureMonitors } from '../fixtures/fixtureApi';
import {
  dashboardAt,
  renderDashboard,
  unreadAlertsApi,
  unreadStatusPages,
  unusedChecksApi,
  unusedMaintenanceApi,
  unusedMonitorChangesApi,
} from '../test-utils';
import { describeCount } from './display';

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
    statusPages: unreadStatusPages(),
    maintenance: unusedMaintenanceApi,
    monitorChanges: unusedMonitorChangesApi,
    alerts: unreadAlertsApi(),
    checks: unusedChecksApi,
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
 * The error the API answers with when it no longer accepts a cursor.
 *
 * @returns The error.
 */
function invalidCursorError(): ApiError {
  return new ApiError({
    status: 400,
    statusText: 'Bad Request',
    method: 'GET',
    url: '/v1/monitors',
    body: {
      success: false,
      status: 400,
      error_code: 'INVALID_CURSOR',
      message: 'The cursor is not valid.',
      request_id: 'test',
    },
  });
}

/**
 * The names on the cards, in the order they are drawn.
 *
 * @returns The names.
 */
function shownNames(): (string | null)[] {
  return screen
    .getAllByRole('listitem')
    .filter((item) => item.dataset['state'] !== undefined)
    .map((item) => within(item).getByRole('link').textContent);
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
 * A fixture monitor whose last check the API never stored.
 *
 * @param name - The monitor's name.
 * @returns The monitor.
 */
function withoutLastCheck(name: string): Monitor {
  return {
    ...fixture(name),
    last_checked_at: null,
    last_outcome: null,
    last_response_ms: null,
  };
}

/**
 * Finds the card holding the named monitor.
 *
 * @param name - The monitor's name.
 * @returns The card.
 */
async function cardFor(name: string): Promise<HTMLElement> {
  const link = await screen.findByRole('link', { name });
  const card = link.closest('li');
  if (card === null) {
    throw new Error(`${name} is not in a card`);
  }
  return card;
}

describe('MonitorListPage', () => {
  it('shows each monitor with its target, state and interval', async () => {
    const checkout = fixture('Checkout API');
    const { api } = apiAnswering([{ items: [checkout], next_cursor: null }]);
    renderDashboard(api, '/monitors');

    const card = within(await cardFor('Checkout API'));
    expect(card.getByText('Up')).toBeInTheDocument();
    expect(card.getByTitle(checkout.check.url)).toBeInTheDocument();
    expect(card.getByText('every 30s')).toBeInTheDocument();
  });

  it('does not repeat a missing check time when no monitor has one', async () => {
    const { api } = apiAnswering([
      { items: [withoutLastCheck('Checkout API')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    await cardFor('Checkout API');
    expect(
      screen.queryByText('Last check not reported')
    ).not.toBeInTheDocument();
  });

  it('shows when each monitor was last checked', async () => {
    const checked = {
      ...fixture('Checkout API'),
      last_checked_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    };
    const { api } = apiAnswering([
      {
        items: [checked, withoutLastCheck('Docs'), fixture('EU edge (new)')],
        next_cursor: null,
      },
    ]);
    renderDashboard(api, '/monitors');

    const card = within(await cardFor('Checkout API'));
    expect(card.getByText('5 minutes ago')).toBeInTheDocument();
    expect(
      within(await cardFor('Docs')).getByText('Last check not reported')
    ).toBeInTheDocument();
    expect(
      within(await cardFor('EU edge (new)')).getByText('Not checked yet')
    ).toBeInTheDocument();
  });

  it('shows how long the last check took', async () => {
    const { api } = apiAnswering([
      {
        items: [
          { ...fixture('Checkout API'), last_response_ms: 182 },
          { ...fixture('Docs'), last_response_ms: null },
        ],
        next_cursor: null,
      },
    ]);
    renderDashboard(api, '/monitors');

    const card = within(await cardFor('Checkout API'));
    expect(card.getByText('182 ms')).toHaveTextContent('Response time 182 ms');
    expect(
      within(await cardFor('Docs')).queryByText('Response time')
    ).not.toBeInTheDocument();
  });

  it('gives the exact time of the last check on keyboard focus', async () => {
    const checkedAt = new Date(Date.now() - 5 * 60_000).toISOString();
    const { api } = apiAnswering([
      {
        items: [{ ...fixture('Checkout API'), last_checked_at: checkedAt }],
        next_cursor: null,
      },
    ]);
    renderDashboard(api, '/monitors');

    const card = within(await cardFor('Checkout API'));
    const time = card.getByText('5 minutes ago');
    act(() => {
      time.focus();
    });

    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      formatDateTime(checkedAt)
    );
  });

  it('says a monitor with no check has none, and invents no state', async () => {
    const { api } = apiAnswering([
      { items: [fixture('EU edge (new)')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    const card = within(await cardFor('EU edge (new)'));
    expect(card.getByText('Not checked yet')).toBeInTheDocument();
    expect(card.queryByText('Unknown')).not.toBeInTheDocument();
    expect(card.queryByText('Up')).not.toBeInTheDocument();
  });

  it('reads a paused monitor as paused', async () => {
    const { api } = apiAnswering([
      { items: [fixture('Legacy admin')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    expect(
      within(await cardFor('Legacy admin')).getByText('Paused')
    ).toBeInTheDocument();
  });

  it('keeps the order the API lists monitors in across pages', async () => {
    const zulu = { ...fixture('Payments webhook receiver'), name: 'Zulu' };
    const { api } = apiAnswering([
      {
        items: [zulu, { ...fixture('Search'), name: 'Beta' }],
        next_cursor: 'page-2',
      },
      {
        items: [
          { ...fixture('Docs'), state: 'degraded', name: 'Alpha' },
          { ...fixture('Checkout API'), name: 'Yankee' },
          { ...fixture('Auth service'), name: 'Bravo' },
          fixture('EU edge (new)'),
          fixture('Legacy admin'),
        ],
        next_cursor: null,
      },
    ]);
    renderDashboard(api, '/monitors');

    await cardFor('Zulu');
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));
    await cardFor('Yankee');

    expect(shownNames()).toEqual([
      'Zulu',
      'Beta',
      'Alpha',
      'EU edge (new)',
      'Yankee',
      'Bravo',
      'Legacy admin',
    ]);
    expect(
      within(screen.getByRole('region', { name: 'Needs a look' })).getByText(
        '3'
      )
    ).toBeInTheDocument();
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
  });

  it('shows the quiet street when nothing is down or degraded', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'quiet', delayMs: 0 }),
      '/monitors'
    );

    expect(await screen.findByTestId('quiet-night')).toHaveTextContent(
      'All quiet.'
    );
    expect(
      screen.queryByRole('region', { name: 'Needs a look' })
    ).not.toBeInTheDocument();
  });

  it('speaks only for the monitors shown while pages remain', async () => {
    const first = { items: [fixture('Checkout API')], next_cursor: 'page-2' };
    const { api } = apiAnswering([
      first,
      first,
      { items: [fixture('Docs')], next_cursor: null },
      first,
    ]);
    renderDashboard(api, '/monitors');

    expect(await screen.findByTestId('quiet-shown')).toHaveTextContent(
      'Nothing down or degraded in the 1 shown'
    );
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Quiet' })).getByText('1 shown')
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));

    expect(await screen.findByTestId('quiet-night')).toBeInTheDocument();
    expect(screen.queryByTestId('quiet-shown')).not.toBeInTheDocument();
    expect(shownNames()).toEqual(['Checkout API', 'Docs']);
  });

  it('reads page one again and drops the all clear when a monitor went down between pages', async () => {
    const checkout = fixture('Checkout API');
    const docs = fixture('Docs');
    const auth = fixture('Auth service');
    const first = { items: [auth, checkout], next_cursor: 'page-2' };
    const refreshed = createPendingGate<MonitorPage>();
    const answers = [
      Promise.resolve(first),
      Promise.resolve(first),
      Promise.resolve({ items: [docs], next_cursor: null }),
      refreshed.promise,
    ];
    const cursors: (string | undefined)[] = [];
    const api: WatchlampApi = {
      source: 'live',
      statusPages: unreadStatusPages(),
      maintenance: unusedMaintenanceApi,
      monitorChanges: unusedMonitorChangesApi,
      alerts: unreadAlertsApi(),
      checks: unusedChecksApi,
      listMonitors: (options) => {
        cursors.push(options?.cursor);
        return (
          answers[cursors.length - 1] ?? Promise.reject(new Error('no answer'))
        );
      },
      getMonitor: () => Promise.reject(new Error('not used')),
    };
    renderDashboard(api, '/monitors');

    await screen.findByTestId('quiet-shown');
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));
    await cardFor('Docs');
    await waitFor(() => {
      expect(cursors).toEqual([undefined, undefined, 'page-2', undefined]);
    });
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
    expect(screen.queryByTestId('quiet-shown')).not.toBeInTheDocument();

    refreshed.release({
      items: [{ ...checkout, state: 'down' }, auth],
      next_cursor: 'page-2b',
    });

    expect(
      await screen.findByRole('region', { name: 'Needs a look' })
    ).toHaveTextContent('Checkout API');
    expect(shownNames()).toEqual(['Checkout API', 'Auth service', 'Docs']);
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
  });

  it('claims nothing when page one cannot be read again', async () => {
    const { api, cursors } = apiAnswering([
      { items: [fixture('Checkout API')], next_cursor: null },
    ]);
    renderDashboard(api, '/monitors');

    await cardFor('Checkout API');
    await waitFor(() => {
      expect(cursors).toEqual([undefined, undefined]);
    });
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
    expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
  });

  it('starts again from page one when the API rejects the cursor', async () => {
    const down = fixture('Payments webhook receiver');
    const cursors: (string | undefined)[] = [];
    const answers = [
      () => Promise.resolve({ items: [down], next_cursor: 'stale' }),
      () => Promise.reject(invalidCursorError()),
      () =>
        Promise.resolve({
          items: [down, fixture('Search')],
          next_cursor: 'fresh',
        }),
      () => Promise.resolve({ items: [fixture('Docs')], next_cursor: null }),
    ];
    const api: WatchlampApi = {
      source: 'live',
      statusPages: unreadStatusPages(),
      maintenance: unusedMaintenanceApi,
      monitorChanges: unusedMonitorChangesApi,
      alerts: unreadAlertsApi(),
      checks: unusedChecksApi,
      listMonitors: (options) => {
        cursors.push(options?.cursor);
        const answer = answers[cursors.length - 1];
        return answer === undefined
          ? Promise.reject(new Error('no answer'))
          : answer();
      },
      getMonitor: () => Promise.reject(new Error('not used')),
    };
    const { container } = renderDashboard(api, '/monitors');
    let sawError = false;
    const observer = new MutationObserver(() => {
      sawError ||= screen.queryByTestId('state-error') !== null;
    });
    observer.observe(container, { childList: true, subtree: true });

    await cardFor('Payments webhook receiver');
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));
    await cardFor('Search');
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));
    await cardFor('Docs');
    observer.disconnect();

    expect(cursors).toEqual([undefined, 'stale', undefined, 'fresh']);
    expect(shownNames()).toEqual([
      'Payments webhook receiver',
      'Search',
      'Docs',
    ]);
    expect(sawError).toBe(false);
  });

  it('shows the error and never all quiet when a page fails to load', async () => {
    const { api } = apiAnswering([
      { items: [fixture('Checkout API')], next_cursor: 'page-2' },
    ]);
    renderDashboard(api, '/monitors');

    await cardFor('Checkout API');
    fireEvent.click(screen.getByRole('button', { name: 'Load more monitors' }));

    expect(await screen.findByTestId('state-error')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
  });

  it('never says all is quiet when every monitor is waiting or paused', async () => {
    const { api } = apiAnswering([
      {
        items: [fixture('EU edge (new)'), fixture('Legacy admin')],
        next_cursor: null,
      },
    ]);
    renderDashboard(api, '/monitors');

    await cardFor('Legacy admin');
    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
    expect(screen.queryByTestId('quiet-shown')).not.toBeInTheDocument();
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

    await cardFor(second!.name);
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

  it('keeps the total when the list is reopened from cache', async () => {
    const { api, cursors } = apiAnswering([
      {
        items: [fixture('Payments webhook receiver')],
        next_cursor: 'next',
        total: 41,
      },
    ]);
    const { unmount } = renderDashboard(api, '/monitors');
    expect(await screen.findByTestId('monitor-count')).toHaveTextContent(
      '41 monitors'
    );
    unmount();
    renderDashboard(api, '/monitors');

    expect(await screen.findByTestId('monitor-count')).toHaveTextContent(
      '41 monitors'
    );
    expect(cursors).toEqual([undefined]);
  });

  it('forgets the total once the API stops reporting one', async () => {
    const down = fixture('Payments webhook receiver');
    const { api, cursors } = apiAnswering([
      { items: [down], next_cursor: 'next', total: 41 },
      { items: [down], next_cursor: 'next' },
    ]);
    const { unmount } = renderDashboard(api, '/monitors');
    await screen.findByText('41 monitors');
    act(() => {
      invalidateQueries(['monitors', 'live']);
    });
    await screen.findByText('1 shown, more to load');
    unmount();
    renderDashboard(api, '/monitors');

    expect(await screen.findByTestId('monitor-count')).toHaveTextContent(
      '1 shown, more to load'
    );
    expect(cursors).toEqual([undefined, undefined]);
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
      statusPages: unreadStatusPages(),
      maintenance: unusedMaintenanceApi,
      monitorChanges: unusedMonitorChangesApi,
      alerts: unreadAlertsApi(),
      checks: unusedChecksApi,
      listMonitors: () => gate.promise,
      getMonitor: () => Promise.reject(new Error('not used')),
    };
    await expectNoPlaceholderWhilePending(dashboardAt(api, '/monitors'), {
      pending: gate,
      extraText: ['Not checked yet', 'Last check not reported'],
    });

    expect(screen.getByTestId('state-loading')).toBeInTheDocument();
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
