import { fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import type { ChecksApi } from '../checks/api';
import type { CheckResult, DailyUptime } from '../checks/schemas';

const PATH = '/monitors/mon_checkout_api';

const CHECK: CheckResult = {
  checked_at: '2026-12-27T08:00:00Z',
  region: 'us-west-2',
  role: 'primary',
  outcome: 'up',
  status_code: 200,
  latency_ms: 142,
  timings: {},
  error_kind: null,
  in_maintenance: false,
};

/**
 * Builds a day.
 *
 * @param fields - What differs from a day without checks.
 * @returns The day.
 */
function day(fields: Partial<DailyUptime> & { day: string }): DailyUptime {
  return {
    partial: false,
    checks: 0,
    failures: 0,
    uptime: null,
    response_samples: 0,
    response_p50_ms: null,
    response_p95_ms: null,
    ...fields,
  };
}

const GAP = day({ day: '2026-12-25' });
const BAD = day({
  day: '2026-12-26',
  checks: 1000,
  failures: 5,
  uptime: 99.5,
  response_samples: 995,
  response_p50_ms: 120,
  response_p95_ms: 410,
});
const TODAY = day({
  day: '2026-12-27',
  partial: true,
  checks: 200,
  uptime: 100,
  response_samples: 200,
  response_p50_ms: 130,
  response_p95_ms: 300,
});

/**
 * The fixture source with its checks replaced.
 *
 * @param checks - The calls to replace.
 * @returns The client.
 */
function apiWith(checks: Partial<ChecksApi>): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, checks: { ...api.checks, ...checks } };
}

/**
 * Finds a card of the history column once it has loaded.
 *
 * @param name - The card's title.
 * @returns Queries within the card.
 */
async function card(name: string) {
  return within(await screen.findByRole('region', { name }));
}

describe('MonitorHistory', () => {
  it('gives the uptime of each span and leaves empty spans without one', async () => {
    renderDashboard(
      apiWith({
        uptime: () =>
          Promise.resolve({ days: [BAD, day({ day: '2026-12-27' })] }),
      }),
      PATH
    );

    const uptime = await card('Uptime');
    const today = (await uptime.findByText('Today', { selector: 'dt' }))
      .parentElement!;
    expect(today).toHaveTextContent('TodayNo dataNo checks ran');
    expect(
      uptime.getByText('7 days', { selector: 'dt' }).parentElement
    ).toHaveTextContent('7 days99.5%5 of 1,000 checks failed');
    expect(uptime.queryByText('100%')).not.toBeInTheDocument();
  });

  it('draws a day without checks as a gap, apart from a passed one', async () => {
    renderDashboard(
      apiWith({ uptime: () => Promise.resolve({ days: [GAP, BAD, TODAY] }) }),
      PATH
    );

    const slider = await screen.findByRole('slider', { name: 'Uptime by day' });
    expect(
      [...slider.querySelectorAll('[data-kind]')].map((bar) =>
        bar.getAttribute('data-kind')
      )
    ).toEqual(['none', 'mixed', 'passed']);
  });

  it('reads the days out from the keyboard', async () => {
    renderDashboard(
      apiWith({ uptime: () => Promise.resolve({ days: [GAP, BAD, TODAY] }) }),
      PATH
    );

    const slider = await screen.findByRole('slider', {
      name: 'Response time by day',
    });
    fireEvent.focus(slider);
    expect(screen.getByTestId('day-readout')).toHaveTextContent(
      'Dec 27, so far95th percentile 300 msMedian 130 ms'
    );
    fireEvent.keyDown(slider, { key: 'ArrowLeft' });
    expect(slider).toHaveAttribute(
      'aria-valuetext',
      'Dec 26, 95th percentile 410 ms, Median 120 ms'
    );
    fireEvent.keyDown(slider, { key: 'Home' });
    expect(slider).toHaveAttribute('aria-valuetext', 'Dec 25, No responses');
    fireEvent.blur(slider);
    expect(screen.queryByTestId('day-readout')).not.toBeInTheDocument();
  });

  it('offers each chart as a table, newest day first', async () => {
    renderDashboard(
      apiWith({ uptime: () => Promise.resolve({ days: [GAP, BAD] }) }),
      PATH
    );

    const figure = within(
      await screen.findByRole('figure', { name: 'Uptime by day' })
    );
    fireEvent.click(figure.getByText('Show as a table'));
    expect(
      figure.getAllByRole('row', { hidden: true }).map((row) => row.textContent)
    ).toEqual([
      'Day (UTC)UptimeChecksFailed',
      'Dec 2699.5%1,0005',
      'Dec 25No data00',
    ]);
  });

  it('says so when no check got a response', async () => {
    renderDashboard(
      apiWith({ uptime: () => Promise.resolve({ days: [GAP] }) }),
      PATH
    );

    const responses = await card('Response time');
    expect(
      await responses.findByText('No response times yet.')
    ).toBeInTheDocument();
    expect(responses.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('lists the latest checks with why one failed', async () => {
    renderDashboard(
      apiWith({
        list: () =>
          Promise.resolve({
            items: [
              CHECK,
              {
                ...CHECK,
                checked_at: '2026-12-27T07:59:30Z',
                region: 'us-east-1',
                outcome: 'down',
                status_code: null,
                latency_ms: 10_000,
                error_kind: 'timeout',
                in_maintenance: true,
              },
            ],
          }),
      }),
      PATH
    );

    const recent = await card('Recent checks');
    const rows = await recent.findAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Up');
    expect(rows[0]).toHaveTextContent('Status code 200');
    expect(rows[0]).toHaveTextContent('Response time 142 ms');
    expect(rows[0]).toHaveTextContent('Region us-west-2');
    expect(rows[1]).toHaveTextContent('Down');
    expect(rows[1]).toHaveTextContent('No response');
    expect(rows[1]).toHaveTextContent(
      'No answer before the timeout · During maintenance'
    );
  });

  it('keeps the checks when the uptime cannot be read', async () => {
    renderDashboard(
      apiWith({ uptime: () => Promise.reject(new Error('boom')) }),
      PATH
    );

    const uptime = await card('Uptime');
    expect(await uptime.findByTestId('state-error')).toBeInTheDocument();
    const recent = await card('Recent checks');
    expect(await recent.findAllByRole('listitem')).toHaveLength(20);
  });

  it('reads no history for a monitor never checked', async () => {
    const refuse = () => Promise.reject(new Error('should not be read'));
    renderDashboard(
      apiWith({ list: refuse, uptime: refuse }),
      '/monitors/mon_new_region'
    );

    expect(await screen.findByText('No check history yet')).toBeInTheDocument();
    expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
  });
});
