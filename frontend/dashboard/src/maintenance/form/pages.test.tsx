import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { FIXTURE_WINDOW } from '../../fixtures/fixtureMaintenance';
import { renderDashboard } from '../../test-utils';
import type { MaintenanceApi } from '../api';
import { NEW_MAINTENANCE_PATH, editMaintenancePath } from '../paths';

const EDIT_PATH = editMaintenancePath(FIXTURE_WINDOW.maintenance_id);

beforeEach(() => {
  vi.stubEnv('TZ', 'America/New_York');
});

afterEach(() => {
  vi.unstubAllEnvs();
});

/**
 * The fixture client with some maintenance calls replaced.
 *
 * @param maintenance - The replacements.
 * @returns The client.
 */
function apiWith(maintenance: Partial<MaintenanceApi> = {}): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, maintenance: { ...api.maintenance, ...maintenance } };
}

/**
 * An error as the API's envelope carries it.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns The error.
 */
function refusal(status: number, code: string): ApiError {
  return new ApiError({
    status,
    statusText: code,
    method: 'POST',
    url: '/v1/maintenance',
    body: {
      success: false,
      message: `Refused with ${code}.`,
      error_code: code,
    },
  });
}

/**
 * Types into a labelled input.
 *
 * @param label - The label.
 * @param value - The new value.
 */
function fill(label: RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

/**
 * Clicks a button by its name.
 *
 * @param name - The name.
 */
function press(name: string): void {
  fireEvent.click(screen.getByRole('button', { name }));
}

/** Fills the new window form with a valid window. */
async function fillNewWindow(): Promise<void> {
  fireEvent.click(
    await screen.findByRole('checkbox', { name: /Checkout API/ })
  );
  fill(/^Title/, 'Cache swap');
  fill(/^Starts/, '2027-01-05T17:30');
  fill(/^Ends/, '2027-01-05T18:30');
}

describe('scheduling a window', () => {
  it('sends the viewer’s times as UTC and opens the new window', async () => {
    const api = apiWith();
    const schedule = vi.spyOn(api.maintenance, 'schedule');
    renderDashboard(api, NEW_MAINTENANCE_PATH);

    await fillNewWindow();
    press('Schedule');

    expect(await screen.findByText('Maintenance scheduled.')).toBeVisible();
    expect(schedule).toHaveBeenCalledExactlyOnceWith({
      title: 'Cache swap',
      description: '',
      starts_at: '2027-01-05T22:30:00.000Z',
      ends_at: '2027-01-05T23:30:00.000Z',
      components: ['mon_checkout_api'],
    });
    expect(screen.getByLabelText(/^Starts/)).toHaveValue('2027-01-05T17:30');
  });

  it('shows what is missing and focuses it, without sending', async () => {
    const schedule = vi.fn<MaintenanceApi['schedule']>();
    renderDashboard(apiWith({ schedule }), NEW_MAINTENANCE_PATH);
    await screen.findByRole('checkbox', { name: /Checkout API/ });

    press('Schedule');

    expect(screen.getByText('Enter a title.')).toBeVisible();
    expect(screen.getByText('Choose at least one component.')).toBeVisible();
    expect(screen.getByLabelText(/^Title/)).toHaveFocus();
    expect(schedule).not.toHaveBeenCalled();
  });

  it('keeps the form after a failure', async () => {
    const schedule = vi
      .fn<MaintenanceApi['schedule']>()
      .mockRejectedValue(refusal(503, 'SERVICE_UNAVAILABLE'));
    renderDashboard(apiWith({ schedule }), NEW_MAINTENANCE_PATH);

    await fillNewWindow();
    press('Schedule');

    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.getByLabelText(/^Title/)).toHaveValue('Cache swap');
    expect(screen.getByRole('button', { name: 'Schedule' })).toBeEnabled();
  });

  it('narrows the components by name', async () => {
    renderDashboard(apiWith(), NEW_MAINTENANCE_PATH);
    await screen.findByRole('checkbox', { name: /Checkout API/ });

    fill(/^Filter components/, 'checkout api');
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    fill(/^Filter components/, 'no such monitor');
    expect(screen.getByText('No components match.')).toBeVisible();
  });

  it('offers the monitors of every page', async () => {
    const api = apiWith();
    const all = await api.listMonitors({ limit: 100 });
    const paged: WatchlampApi = {
      ...api,
      listMonitors: ({ cursor } = {}) =>
        Promise.resolve(
          cursor === undefined
            ? { items: all.items.slice(0, 1), next_cursor: 'c2' }
            : { items: all.items.slice(1), next_cursor: null }
        ),
    };
    renderDashboard(paged, NEW_MAINTENANCE_PATH);

    expect(await screen.findAllByRole('checkbox')).toHaveLength(
      all.items.length
    );
  });
});

describe('editing a window', () => {
  it('fills the form in the viewer’s timezone, with text as written', async () => {
    renderDashboard(apiWith(), EDIT_PATH);

    expect(await screen.findByLabelText(/^Starts/)).toHaveValue(
      '2027-02-02T17:00'
    );
    expect(screen.getByLabelText(/^Description/)).toHaveValue(
      'Checkout & search may be slow.'
    );
    expect(
      await screen.findByRole('checkbox', { name: /Checkout API/ })
    ).toBeChecked();
  });

  it('saves only the change, then saves again on the new version', async () => {
    const api = apiWith();
    const update = vi.spyOn(api.maintenance, 'update');
    renderDashboard(api, EDIT_PATH);
    await screen.findByLabelText(/^Title/);

    fill(/^Title/, 'Renamed');
    press('Save changes');
    expect(await screen.findByText('Changes saved.')).toBeVisible();
    fill(/^Title/, 'Renamed again');
    press('Save changes');
    expect(await screen.findByText('Changes saved.')).toBeVisible();

    expect(update.mock.calls.map(([, body]) => body)).toEqual([
      { version: 1, title: 'Renamed' },
      { version: 2, title: 'Renamed again' },
    ]);
  });

  it('sends nothing when nothing changed', async () => {
    const update = vi.fn<MaintenanceApi['update']>();
    renderDashboard(apiWith({ update }), EDIT_PATH);
    await screen.findByLabelText(/^Title/);

    press('Save changes');

    expect(screen.getByText('There are no changes to save.')).toBeVisible();
    expect(update).not.toHaveBeenCalled();
  });

  it('keeps the edits on a version conflict until the latest is loaded', async () => {
    const api = apiWith();
    renderDashboard(api, EDIT_PATH);
    await screen.findByLabelText(/^Title/);
    await api.maintenance.update(FIXTURE_WINDOW.maintenance_id, {
      version: 1,
      title: 'Theirs',
    });

    fill(/^Title/, 'Mine');
    press('Save changes');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Someone changed this window'
    );
    expect(screen.getByLabelText(/^Title/)).toHaveValue('Mine');

    press('Load latest');
    await waitFor(() => {
      expect(screen.getByLabelText(/^Title/)).toHaveValue('Theirs');
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fill(/^Title/, 'Mine again');
    press('Save changes');
    expect(await screen.findByText('Changes saved.')).toBeVisible();
  });

  it('puts a refused window under the end time', async () => {
    const update = vi
      .fn<MaintenanceApi['update']>()
      .mockRejectedValue(refusal(422, 'INVALID_WINDOW'));
    renderDashboard(apiWith({ update }), EDIT_PATH);
    await screen.findByLabelText(/^Title/);

    fill(/^Ends/, '2027-02-02T19:00');
    press('Save changes');

    await waitFor(() => {
      expect(screen.getByLabelText(/^Ends/)).toHaveAccessibleDescription(
        /at most 14 days later/
      );
    });
  });

  it('keeps a component the org no longer lists removable', async () => {
    const get = vi
      .fn<MaintenanceApi['get']>()
      .mockResolvedValue({ ...FIXTURE_WINDOW, components: ['mon_gone'] });
    renderDashboard(apiWith({ get }), EDIT_PATH);

    const gone = await screen.findByRole('checkbox', {
      name: /no longer listed/,
    });
    expect(gone).toBeChecked();
    fireEvent.click(gone);
    expect(
      screen.queryByRole('checkbox', { name: /no longer listed/ })
    ).not.toBeInTheDocument();
  });

  it('says when the window does not exist', async () => {
    renderDashboard(apiWith(), editMaintenancePath('mnt_unknown'));

    expect(
      await screen.findByText('Maintenance window not found')
    ).toBeVisible();
  });

  it('retries a failed read', async () => {
    const get = vi
      .fn<MaintenanceApi['get']>()
      .mockRejectedValueOnce(refusal(503, 'SERVICE_UNAVAILABLE'))
      .mockResolvedValue(FIXTURE_WINDOW);
    renderDashboard(apiWith({ get }), EDIT_PATH);

    fireEvent.click(
      await screen.findByRole('button', { name: /again|retry/i })
    );

    expect(await screen.findByLabelText(/^Title/)).toHaveValue(
      FIXTURE_WINDOW.title
    );
  });
});

describe('cancelling a window', () => {
  /** Opens the confirm dialog and returns it. */
  async function openConfirm(): Promise<HTMLElement> {
    await screen.findByLabelText(/^Title/);
    press('Cancel maintenance');
    return screen.findByRole('dialog');
  }

  it('cancels only once confirmed', async () => {
    const api = apiWith();
    const cancel = vi.spyOn(api.maintenance, 'cancel');
    renderDashboard(api, EDIT_PATH);

    const dialog = await openConfirm();
    expect(cancel).not.toHaveBeenCalled();
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Cancel maintenance' })
    );

    expect(
      await screen.findByText('Maintenance window cancelled.')
    ).toBeVisible();
    expect(cancel).toHaveBeenCalledExactlyOnceWith(
      FIXTURE_WINDOW.maintenance_id
    );
  });

  it('counts a window that is already gone as cancelled', async () => {
    const cancel = vi
      .fn<MaintenanceApi['cancel']>()
      .mockRejectedValue(refusal(404, 'NOT_FOUND'));
    renderDashboard(apiWith({ cancel }), EDIT_PATH);

    fireEvent.click(
      within(await openConfirm()).getByRole('button', {
        name: 'Cancel maintenance',
      })
    );

    expect(
      await screen.findByText('Maintenance window cancelled.')
    ).toBeVisible();
  });

  it('stays open and says why when it fails', async () => {
    const cancel = vi
      .fn<MaintenanceApi['cancel']>()
      .mockRejectedValue(refusal(503, 'SERVICE_UNAVAILABLE'));
    renderDashboard(apiWith({ cancel }), EDIT_PATH);
    const dialog = await openConfirm();

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Cancel maintenance' })
    );

    expect(await within(dialog).findByRole('alert')).toBeVisible();
  });
});
