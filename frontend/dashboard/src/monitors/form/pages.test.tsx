import { fireEvent, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import {
  createPendingGate,
  expectNoPlaceholderWhilePending,
} from '@webbpulse/vitest-config/pending';
import { describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import type { Monitor } from '../../api/schemas';
import { createFixtureApi, fixtureMonitors } from '../../fixtures/fixtureApi';
import { dashboardAt, renderDashboard } from '../../test-utils';
import type { MonitorChangesApi } from '../api';
import { editMonitorPath, NEW_MONITOR_PATH } from '../paths';

const MONITOR = fixtureMonitors().find(({ name }) => name === 'Checkout API')!;
const EDIT_PATH = editMonitorPath(MONITOR.monitor_id);

/**
 * The fixture client with some monitor changes replaced.
 *
 * @param changes - The replacements.
 * @returns The client.
 */
function apiWith(changes: Partial<MonitorChangesApi> = {}): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, monitorChanges: { ...api.monitorChanges, ...changes } };
}

/**
 * An error as the API's envelope carries it.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @param details - The refused fields of a 422.
 * @returns The error.
 */
function refusal(status: number, code: string, details?: unknown): ApiError {
  return new ApiError({
    status,
    statusText: code,
    method: 'POST',
    url: '/v1/monitors',
    body: {
      success: false,
      message: `Refused with ${code}.`,
      error_code: code,
      details,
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

describe('creating a monitor', () => {
  it('sends the form and opens the new monitor', async () => {
    const api = apiWith();
    const create = vi.spyOn(api.monitorChanges, 'create');
    renderDashboard(api, NEW_MONITOR_PATH);

    expect(screen.getByRole('combobox', { name: 'Method' })).toHaveTextContent(
      'GET'
    );
    expect(screen.getByRole('combobox', { name: 'Check' })).toHaveTextContent(
      'Every 5 minutes'
    );
    fill(/^Name/, 'Search API');
    fill(/^URL/, 'https://search.example.com/health');
    fill(/^Slow above/, '800');
    fireEvent.click(screen.getByRole('switch', { name: /Follow redirects/ }));
    press('Create monitor');

    expect(
      await screen.findByRole('heading', { name: 'Search API' })
    ).toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith({
      name: 'Search API',
      check: {
        method: 'GET',
        url: 'https://search.example.com/health',
        headers: {},
        timeout_ms: 10000,
        expected_status: [{ low: 200, high: 399 }],
        assertion: null,
        follow_redirects: true,
        max_latency_ms: 800,
      },
      interval_s: 300,
      threshold: 2,
    });
  });

  it('shows what is missing and focuses it, without sending', () => {
    const create = vi.fn<MonitorChangesApi['create']>();
    renderDashboard(apiWith({ create }), NEW_MONITOR_PATH);

    press('Create monitor');

    expect(screen.getByText('Enter a name.')).toBeVisible();
    expect(screen.getByText('Enter the URL to check.')).toBeVisible();
    expect(screen.getByLabelText(/^Name/)).toHaveFocus();
    expect(create).not.toHaveBeenCalled();
  });

  it('puts a refused field under its input until it is edited', async () => {
    const create = vi.fn<MonitorChangesApi['create']>().mockRejectedValue(
      refusal(422, 'VALIDATION_ERROR', [
        {
          field: 'check',
          message: 'Value error, the address is not public',
          type: 'value_error',
        },
      ])
    );
    renderDashboard(apiWith({ create }), NEW_MONITOR_PATH);
    fill(/^Name/, 'Router');
    fill(/^URL/, 'https://10.0.0.1/');
    press('Create monitor');

    expect(await screen.findByText('The address is not public.')).toBeVisible();
    expect(screen.getByLabelText(/^URL/)).toHaveFocus();
    expect(screen.getByLabelText(/^URL/)).toBeInvalid();

    fill(/^URL/, 'https://example.com/');

    expect(screen.queryByText('The address is not public.')).toBeNull();
  });

  it('keeps the form and says so on the button while saving', async () => {
    const gate = createPendingGate<Monitor>();
    const api = apiWith({ create: () => gate.promise });

    await expectNoPlaceholderWhilePending(dashboardAt(api, NEW_MONITOR_PATH));
    fill(/^Name/, 'Search API');
    fill(/^URL/, 'https://search.example.com/');
    press('Create monitor');

    expect(
      await screen.findByRole('button', { name: /Creating/ })
    ).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Search API');
    expect(screen.getByLabelText(/^Name/)).toBeDisabled();
    gate.reject(refusal(403, 'PLAN_LIMIT_EXCEEDED'));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Refused with PLAN_LIMIT_EXCEEDED.'
    );
  });
});

describe('editing a monitor', () => {
  it('fills the form and sends only what changed', async () => {
    const api = apiWith();
    const update = vi.spyOn(api.monitorChanges, 'update');
    renderDashboard(api, EDIT_PATH);

    expect(await screen.findByLabelText(/^URL/)).toHaveValue(MONITOR.check.url);
    fill(/^Failures before down/, '4');
    press('Save changes');

    expect(await screen.findByText('Changes saved.')).toBeVisible();
    expect(update).toHaveBeenCalledExactlyOnceWith(MONITOR.monitor_id, {
      version: MONITOR.version,
      threshold: 4,
    });
  });

  it('sends nothing when nothing changed', async () => {
    const update = vi.fn<MonitorChangesApi['update']>();
    renderDashboard(apiWith({ update }), EDIT_PATH);
    await screen.findByLabelText(/^Name/);

    press('Save changes');

    expect(screen.getByText('There are no changes to save.')).toBeVisible();
    expect(update).not.toHaveBeenCalled();
  });

  it('offers to reload after a version conflict', async () => {
    const api = apiWith();
    renderDashboard(api, EDIT_PATH);
    await screen.findByLabelText(/^Name/);
    await api.monitorChanges.update(MONITOR.monitor_id, {
      version: MONITOR.version,
      name: 'Renamed elsewhere',
    });

    fill(/^Name/, 'Mine');
    press('Save changes');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'changed elsewhere'
    );
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Mine');
    press('Reload');

    expect(await screen.findByText('Loaded the latest version.')).toBeVisible();
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Renamed elsewhere');
    fill(/^Name/, 'Mine');
    press('Save changes');
    expect(await screen.findByText('Changes saved.')).toBeVisible();
  });

  it('deletes behind a dialog that names the monitor', async () => {
    const api = apiWith();
    const remove = vi.spyOn(api.monitorChanges, 'remove');
    renderDashboard(api, EDIT_PATH);
    fireEvent.click(
      await screen.findByRole('button', { name: 'Delete monitor' })
    );
    const dialog = await screen.findByRole('dialog', {
      name: 'Delete Checkout API?',
    });
    expect(remove).not.toHaveBeenCalled();

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Delete monitor' })
    );

    expect(await screen.findByTestId('monitor-count')).toBeInTheDocument();
    expect(remove).toHaveBeenCalledExactlyOnceWith(MONITOR.monitor_id);
    expect(screen.queryByText('Checkout API')).toBeNull();
  });

  it('saves no edits when a delete is confirmed and refused', async () => {
    const update = vi.fn<MonitorChangesApi['update']>();
    const remove = vi
      .fn<MonitorChangesApi['remove']>()
      .mockRejectedValue(refusal(503, 'SERVICE_UNAVAILABLE'));
    renderDashboard(apiWith({ update, remove }), EDIT_PATH);
    await screen.findByLabelText(/^Name/);
    fill(/^Name/, 'Unsaved name');
    press('Delete monitor');
    const dialog = await screen.findByRole('dialog', {
      name: 'Delete Checkout API?',
    });

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Delete monitor' })
    );

    expect(
      await screen.findByText('Refused with SERVICE_UNAVAILABLE.')
    ).toBeInTheDocument();
    expect(remove).toHaveBeenCalledExactlyOnceWith(MONITOR.monitor_id);
    expect(update).not.toHaveBeenCalled();
  });

  it('says when the monitor does not exist', async () => {
    renderDashboard(apiWith(), editMonitorPath('mon_missing'));

    expect(await screen.findByText('Monitor not found')).toBeVisible();
  });
});
