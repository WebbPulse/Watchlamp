import { fireEvent, screen, within } from '@testing-library/react';
import {
  createPendingGate,
  expectNoPlaceholderWhilePending,
} from '@webbpulse/vitest-config/pending';
import { describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../api/client';
import type { Monitor } from '../api/schemas';
import { createFixtureApi, fixtureMonitors } from '../fixtures/fixtureApi';
import {
  dashboardAt,
  renderDashboard,
  unreadAlertsApi,
  unreadStatusPages,
  unusedIncidentsApi,
  unusedMaintenanceApi,
  unusedMonitorChangesApi,
} from '../test-utils';

/**
 * Finds the fixture monitor with the given ID.
 *
 * @param id - The monitor's ID.
 * @returns The monitor.
 */
function fixture(id: string): Monitor {
  const found = fixtureMonitors().find((monitor) => monitor.monitor_id === id);
  if (found === undefined) {
    throw new Error(`No fixture monitor ${id}`);
  }
  return found;
}

/**
 * A signed-in client whose single-monitor read answers with the given
 * results in turn, recording each ID it is asked for.
 *
 * @param answers - What each read resolves or rejects with.
 * @returns The client and the IDs it read.
 */
function apiReading(answers: readonly (Monitor | Error)[]) {
  const reads: string[] = [];
  const api: WatchlampApi = {
    source: 'live',
    statusPages: unreadStatusPages(),
    maintenance: unusedMaintenanceApi,
    monitorChanges: unusedMonitorChangesApi,
    incidents: unusedIncidentsApi,
    alerts: unreadAlertsApi(),
    listMonitors: () => Promise.reject(new Error('not used')),
    getMonitor: (monitorId) => {
      reads.push(monitorId);
      const answer = answers[Math.min(reads.length, answers.length) - 1];
      if (answer === undefined) {
        return Promise.reject(new Error('no answer'));
      }
      return answer instanceof Error
        ? Promise.reject(answer)
        : Promise.resolve(answer);
    },
  };
  return { api, reads };
}

describe('MonitorDetailPage', () => {
  it('shows the monitor, its state and its check configuration', async () => {
    const checkout = fixture('mon_checkout_api');
    const { api, reads } = apiReading([checkout]);
    renderDashboard(api, '/monitors/mon_checkout_api');

    expect(
      await screen.findByRole('heading', { name: 'Checkout API', level: 1 })
    ).toBeInTheDocument();
    expect(reads).toEqual(['mon_checkout_api']);
    expect(screen.getByText('Up')).toBeInTheDocument();
    expect(screen.getByText('every 30 seconds')).toBeInTheDocument();
    expect(screen.getByText('200–299, 304')).toBeInTheDocument();
    expect(
      screen.getByText('JSON path $.status equals "ok"')
    ).toBeInTheDocument();
    expect(screen.getByText('800 ms')).toBeInTheDocument();
    expect(
      screen.getByText('after 3 failed checks in a row')
    ).toBeInTheDocument();
  });

  it('names the headers it sends without their values', async () => {
    const webhook = fixture('mon_payments_webhook');
    const { api } = apiReading([webhook]);
    renderDashboard(api, '/monitors/mon_payments_webhook');

    expect(await screen.findByText('Authorization')).toBeInTheDocument();
    expect(screen.queryByText(/\*{4}/)).not.toBeInTheDocument();
  });

  it.each<[string, Partial<Monitor>, string, string]>([
    ['up', { state: 'up' }, 'Coming soon', 'No check history yet'],
    ['paused', { state: 'paused' }, 'Coming soon', 'No check history yet'],
    [
      'resumed',
      { state: 'pending', last_checked_at: '2026-12-27T08:00:00Z' },
      'Coming soon',
      'No check history yet',
    ],
    [
      'never checked',
      { state: 'pending', last_checked_at: null },
      'No check history yet',
      'Coming soon',
    ],
  ])(
    'titles the history of a monitor that is %s honestly',
    async (_case, fields, shown, absent) => {
      const { api } = apiReading([
        { ...fixture('mon_checkout_api'), ...fields },
      ]);
      renderDashboard(api, '/monitors/mon_checkout_api');

      const history = within(await screen.findByTestId('monitor-history'));
      expect(history.getByText(shown)).toBeInTheDocument();
      expect(history.queryByText(absent)).not.toBeInTheDocument();
      expect(
        history.getByText(
          'Recent checks, uptime and response times will show here.'
        )
      ).toBeInTheDocument();
    }
  );

  it('draws no history the API does not serve', async () => {
    const { api } = apiReading([fixture('mon_checkout_api')]);
    renderDashboard(api, '/monitors/mon_checkout_api');

    expect(await screen.findByTestId('monitor-history')).toBeInTheDocument();
    expect(screen.queryByRole('figure')).not.toBeInTheDocument();
    expect(screen.queryByText(/uptime \d/i)).not.toBeInTheDocument();
  });

  it('says a monitor never checked has no checks yet', async () => {
    const fresh = fixtureMonitors().find(
      (monitor) => monitor.state === 'pending'
    );
    expect(fresh).toBeDefined();
    const { api } = apiReading([fresh!]);
    renderDashboard(api, `/monitors/${fresh!.monitor_id}`);

    expect(await screen.findByText('No checks yet')).toBeInTheDocument();
    expect(screen.queryByText('Unknown')).not.toBeInTheDocument();
  });

  it('says when the monitor does not exist', async () => {
    renderDashboard(
      createFixtureApi({ delayMs: 0 }),
      '/monitors/mon_does_not_exist'
    );

    expect(await screen.findByText('Monitor not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'All monitors' })).toHaveAttribute(
      'href',
      '/monitors'
    );
  });

  it('shows the error and reads again on retry', async () => {
    const { api, reads } = apiReading([
      new Error('boom'),
      fixture('mon_checkout_api'),
    ]);
    renderDashboard(api, '/monitors/mon_checkout_api');

    expect(await screen.findByTestId('state-error')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /retry|try again/i }));

    expect(
      await screen.findByRole('heading', { name: 'Checkout API', level: 1 })
    ).toBeInTheDocument();
    expect(reads.length).toBeGreaterThanOrEqual(2);
  });

  it('shows only a loading state while the read is pending', async () => {
    const gate = createPendingGate<Monitor>();
    const api: WatchlampApi = {
      source: 'live',
      statusPages: unreadStatusPages(),
      maintenance: unusedMaintenanceApi,
      monitorChanges: unusedMonitorChangesApi,
      incidents: unusedIncidentsApi,
      alerts: unreadAlertsApi(),
      listMonitors: () => Promise.reject(new Error('not used')),
      getMonitor: () => gate.promise,
    };
    await expectNoPlaceholderWhilePending(
      dashboardAt(api, '/monitors/mon_checkout_api'),
      { pending: gate, extraText: ['No checks yet', 'Monitor not found'] }
    );

    expect(screen.getByTestId('state-loading')).toBeInTheDocument();
  });
});
