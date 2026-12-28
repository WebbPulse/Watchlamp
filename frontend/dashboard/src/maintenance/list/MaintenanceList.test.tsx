import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { FIXTURE_WINDOW } from '../../fixtures/fixtureMaintenance';
import { dashboardAt, renderDashboard } from '../../test-utils';
import type { MaintenanceApi } from '../api';
import { MAINTENANCE_PATH, editMaintenancePath } from '../paths';
import type { MaintenancePage } from '../schemas';

beforeEach(() => {
  vi.stubEnv('TZ', 'America/New_York');
  vi.useFakeTimers({
    toFake: ['Date'],
    now: new Date('2026-12-27T12:00:00Z'),
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

/**
 * The fixture client with another maintenance list.
 *
 * @param list - The list call.
 * @returns The client.
 */
function apiListing(list: MaintenanceApi['list']): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, maintenance: { ...api.maintenance, list } };
}

/**
 * The API's refusal of a list read.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns The error.
 */
function refusal(status: number, code: string): ApiError {
  return new ApiError({
    status,
    statusText: code,
    method: 'GET',
    url: '/v1/maintenance',
    body: { success: false, message: `Refused: ${code}.`, error_code: code },
  });
}

/** Page one of two, holding one upcoming window. */
const PAGE_ONE: MaintenancePage = {
  items: [FIXTURE_WINDOW],
  next_cursor: 'next',
  total: 2,
  total_is_lower_bound: false,
};

/** Page two of two, holding one window in progress. */
const PAGE_TWO: MaintenancePage = {
  items: [
    {
      ...FIXTURE_WINDOW,
      maintenance_id: 'mnt_live',
      title: 'Live work',
      starts_at: '2026-12-27T11:00:00Z',
      ends_at: '2026-12-27T13:00:00Z',
    },
  ],
  next_cursor: null,
  total: null,
};

it('groups the windows by phase, with times, components and a total', async () => {
  renderDashboard(createFixtureApi({ delayMs: 0 }), MAINTENANCE_PATH);

  const upcoming = await screen.findByRole('region', { name: 'Upcoming' });
  expect(
    within(upcoming).getByRole('link', { name: 'Database upgrade' })
  ).toHaveAttribute('href', editMaintenancePath(FIXTURE_WINDOW.maintenance_id));
  expect(within(upcoming).getByText(/Feb 2, 2027, 5:00/)).toBeVisible();
  expect(await within(upcoming).findByText('Checkout API')).toBeVisible();
  expect(
    within(screen.getByRole('region', { name: 'In progress' })).getByText(
      'Search reindex'
    )
  ).toBeVisible();
  expect(
    within(screen.getByRole('region', { name: 'Past' })).getByText(
      'Certificate renewal'
    )
  ).toBeVisible();
  expect(screen.getByTestId('maintenance-count')).toHaveTextContent(
    '3 maintenance windows'
  );
  expect(screen.getByText(/Times are in America\/New_York\./)).toBeVisible();
});

it('loads the next page by itself and calls no group complete before it', async () => {
  let answer: (page: MaintenancePage) => void = () => undefined;
  const list = vi.fn<MaintenanceApi['list']>(({ cursor } = {}) =>
    cursor === undefined
      ? Promise.resolve(PAGE_ONE)
      : new Promise((resolve) => {
          answer = resolve;
        })
  );
  renderDashboard(apiListing(list), MAINTENANCE_PATH);

  expect(await screen.findByText('1 shown')).toBeVisible();
  expect(screen.getByTestId('maintenance-count')).toHaveTextContent(
    '2 maintenance windows'
  );
  await waitFor(() => {
    expect(list).toHaveBeenLastCalledWith(
      expect.objectContaining({ cursor: 'next' })
    );
  });
  act(() => {
    answer(PAGE_TWO);
  });

  expect(
    await screen.findByRole('region', { name: 'In progress' })
  ).toHaveTextContent('Live work');
  expect(screen.queryByText('1 shown')).not.toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Load more maintenance' })
  ).not.toBeInTheDocument();
});

it('stops at a page that fails and resumes on retry', async () => {
  const list = vi
    .fn<MaintenanceApi['list']>()
    .mockResolvedValueOnce(PAGE_ONE)
    .mockRejectedValueOnce(refusal(503, 'SERVICE_UNAVAILABLE'))
    .mockResolvedValueOnce(PAGE_TWO);
  renderDashboard(apiListing(list), MAINTENANCE_PATH);

  const failure = await screen.findByTestId('state-error');
  expect(screen.getByText('Database upgrade')).toBeVisible();
  expect(list).toHaveBeenCalledTimes(2);
  fireEvent.click(within(failure).getByRole('button'));

  expect(await screen.findByText('Live work')).toBeVisible();
});

it('starts again when the API no longer accepts the cursor', async () => {
  const list = vi
    .fn<MaintenanceApi['list']>()
    .mockResolvedValueOnce(PAGE_ONE)
    .mockRejectedValueOnce(refusal(400, 'INVALID_CURSOR'))
    .mockResolvedValueOnce({ ...PAGE_TWO, total: 1 });
  renderDashboard(apiListing(list), MAINTENANCE_PATH);

  expect(await screen.findByText('Live work')).toBeVisible();
  expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
});

it('says when there is no maintenance', async () => {
  renderDashboard(
    createFixtureApi({ delayMs: 0, scenario: 'empty' }),
    MAINTENANCE_PATH
  );

  expect(await screen.findByText('No maintenance yet')).toBeVisible();
});

it('shows why the list failed', async () => {
  renderDashboard(
    createFixtureApi({ delayMs: 0, scenario: 'error' }),
    MAINTENANCE_PATH
  );

  expect(
    await screen.findByText('Maintenance is unavailable right now.')
  ).toBeVisible();
});

it('never reopens on rows from before a change', async () => {
  const api = createFixtureApi({ delayMs: 0 });
  const first = render(dashboardAt(api, MAINTENANCE_PATH));
  await screen.findByText('Database upgrade');
  first.unmount();
  await api.maintenance.cancel(FIXTURE_WINDOW.maintenance_id);

  renderDashboard(api, MAINTENANCE_PATH);

  expect(screen.queryByText('Database upgrade')).not.toBeInTheDocument();
  expect(await screen.findByText('Search reindex')).toBeVisible();
  expect(screen.queryByText('Database upgrade')).not.toBeInTheDocument();
});
