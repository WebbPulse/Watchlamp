import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { createFixtureApi, fixtureMonitors } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';

const MONITOR = fixtureMonitors().find(({ name }) => name === 'Checkout API')!;

/**
 * Opens a monitor's menu in the list and picks an item.
 *
 * @param item - The item's name.
 * @param name - The monitor's name.
 */
async function choose(item: string, name = 'Checkout API'): Promise<void> {
  fireEvent.keyDown(
    await screen.findByRole('button', { name: `Actions for ${name}` }),
    { key: 'Enter' }
  );
  fireEvent.click(await screen.findByRole('menuitem', { name: item }));
}

/**
 * The list's card for the monitor under test.
 *
 * @returns The card.
 */
function card(): HTMLElement {
  return screen.getByRole('link', { name: 'Checkout API' }).closest('li')!;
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
    method: 'DELETE',
    url: '/v1/monitors',
    body: { success: false, message: `Refused: ${code}.`, error_code: code },
  });
}

/**
 * Renders the list over the fixtures.
 *
 * @param path - The list's address, with any filter.
 * @returns The client it reads.
 */
function renderList(path = '/monitors'): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0, scenario: 'quiet' });
  renderDashboard(api, path);
  return api;
}

describe('MonitorActions', () => {
  it('pauses a monitor and resumes it', async () => {
    const api = renderList();
    const update = vi.spyOn(api.monitorChanges, 'update');

    await choose('Pause');
    await waitFor(() => {
      expect(card()).toHaveAttribute('data-state', 'paused');
    });
    expect(update).toHaveBeenLastCalledWith(MONITOR.monitor_id, {
      version: MONITOR.version,
      paused: true,
    });

    await choose('Resume');
    await waitFor(() => {
      expect(card()).not.toHaveAttribute('data-state', 'paused');
    });
    expect(update).toHaveBeenLastCalledWith(MONITOR.monitor_id, {
      version: MONITOR.version + 1,
      paused: false,
    });
  });

  it('says a monitor changed elsewhere and reloads the list', async () => {
    const api = renderList();
    await screen.findByRole('link', { name: 'Checkout API' });
    await api.monitorChanges.update(MONITOR.monitor_id, {
      version: MONITOR.version,
      interval_s: 180,
    });

    await choose('Pause');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'changed elsewhere'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
    expect(screen.queryByRole('alert')).toBeNull();

    await waitFor(() => {
      expect(card()).toHaveTextContent('every 3 minutes');
    });
    await choose('Pause');
    await waitFor(() => {
      expect(card()).toHaveAttribute('data-state', 'paused');
    });
  });

  it('opens the edit form', async () => {
    renderList();

    await choose('Edit');

    expect(await screen.findByLabelText(/^Name/)).toHaveValue('Checkout API');
  });

  it('lists an edit at once, so the next action sends the new version', async () => {
    const api = renderList();
    const update = vi.spyOn(api.monitorChanges, 'update');
    await choose('Edit');
    fireEvent.change(await screen.findByLabelText(/^Name/), {
      target: { value: 'Checkout v2' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Changes saved.');

    vi.spyOn(api, 'listMonitors').mockReturnValue(new Promise(() => undefined));
    fireEvent.click(screen.getAllByRole('link', { name: 'Monitors' })[0]!);
    await choose('Pause', 'Checkout v2');

    expect(update).toHaveBeenLastCalledWith(MONITOR.monitor_id, {
      version: MONITOR.version + 1,
      paused: true,
    });
  });

  it('deletes only once confirmed, and drops the monitor', async () => {
    const api = renderList();
    const remove = vi.spyOn(api.monitorChanges, 'remove');

    await choose('Delete');
    const dialog = await screen.findByRole('dialog', {
      name: 'Delete Checkout API?',
    });
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Delete monitor' })
    );

    await waitFor(() => {
      expect(screen.queryByText('Checkout API')).toBeNull();
    });
  });

  it('drops a monitor from a filtered list once it no longer matches', async () => {
    renderList('/monitors?state=up');

    await choose('Pause');

    await waitFor(() => {
      expect(screen.queryByRole('link', { name: 'Checkout API' })).toBeNull();
    });
    expect(screen.getByTestId('monitor-count')).toHaveTextContent(
      '11 monitors'
    );
  });

  it('drops a deleted monitor from a filtered list', async () => {
    renderList('/monitors?q=checkout+api');

    await choose('Delete');
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', {
        name: 'Delete monitor',
      })
    );

    expect(await screen.findByText('No monitors match')).toBeInTheDocument();
  });

  it('keeps the dialog open with the reason a delete failed', async () => {
    const api = renderList();
    vi.spyOn(api.monitorChanges, 'remove').mockRejectedValue(
      refusal(503, 'SERVICE_UNAVAILABLE')
    );

    await choose('Delete');
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Delete monitor' })
    );

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Refused: SERVICE_UNAVAILABLE.'
    );
  });
});
