import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import type { ApiError } from '@webbpulse/api-client';
import { describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { fixtureError } from '../../fixtures/answers';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import type { AlertsApi } from '../api';

/**
 * The fixture client with some alert calls replaced.
 *
 * @param alerts - The calls to replace.
 * @returns The client.
 */
function apiWith(alerts: Partial<AlertsApi> = {}): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, alerts: { ...api.alerts, ...alerts } };
}

/**
 * The API's error for a change to a channel.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns The error.
 */
function refusal(status: number, code: string): ApiError {
  return fixtureError({
    status,
    code,
    message: `Refused with ${code}.`,
    path: '/v1/alert-sinks/x',
    method: 'PATCH',
  });
}

/**
 * Waits for a channel's row.
 *
 * @param name - The channel's name.
 * @returns The list item.
 */
async function rowOf(name: string): Promise<HTMLElement> {
  const label = await screen.findByText(name);
  const row = label.closest('li');
  if (row === null) {
    throw new Error(`${name} is not in a list`);
  }
  return row;
}

/**
 * Opens a channel's delete confirmation and confirms it.
 *
 * @param name - The channel's name.
 */
async function confirmDelete(name: string): Promise<void> {
  const row = await rowOf(name);
  fireEvent.click(within(row).getByRole('button', { name: `Delete ${name}` }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Delete channel' })
  );
}

describe('AlertChannelsPage', () => {
  it('lists every kind of channel with its state', async () => {
    renderDashboard(apiWith(), '/alerts');

    expect(await rowOf('On-call email')).toHaveTextContent(/Email.*On/);
    expect(await rowOf('Incident webhook')).toHaveTextContent(/Webhook/);
    expect(await rowOf('Platform team')).toHaveTextContent(/Standupless.*On/);
    expect(await rowOf('Linear triage')).toHaveTextContent(/Linear.*Off/);
    expect(screen.getByTestId('channel-count')).toHaveTextContent('4 channels');
  });

  it('says that every enabled channel receives every alert', () => {
    renderDashboard(apiWith(), '/alerts');

    expect(
      screen.getByText(/Every channel that is on receives every alert/)
    ).toBeInTheDocument();
  });

  it('shows why Watchlamp turned a channel off, only on that channel', async () => {
    renderDashboard(apiWith(), '/alerts');

    const stopped = await rowOf('Incident webhook');
    expect(stopped).toHaveTextContent('Stopped');
    expect(stopped).toHaveTextContent(
      'the receiver refused the delivery with 410'
    );
    expect(await rowOf('Linear triage')).not.toHaveTextContent(
      'turned this channel off'
    );
  });

  it('turns a channel off with the version it read', async () => {
    const api = apiWith();
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, '/alerts');

    const row = await rowOf('On-call email');
    fireEvent.click(within(row).getByRole('switch'));

    await waitFor(() => {
      expect(within(row).getByRole('switch')).toBeEnabled();
    });
    expect(within(row).getByRole('switch')).not.toBeChecked();
    expect(update).toHaveBeenCalledExactlyOnceWith('snk_oncall_email', {
      version: 1,
      enabled: false,
    });
  });

  it('clears the reason once a stopped channel is turned back on', async () => {
    renderDashboard(apiWith(), '/alerts');

    const row = await rowOf('Incident webhook');
    fireEvent.click(within(row).getByRole('switch'));

    await waitFor(() => {
      expect(row).not.toHaveTextContent('turned this channel off');
    });
    expect(within(row).getByRole('switch')).toBeChecked();
  });

  it('puts the switch back and says why when a change is refused', async () => {
    renderDashboard(
      apiWith({
        updateChannel: () =>
          Promise.reject(refusal(503, 'SECRETS_UNAVAILABLE')),
      }),
      '/alerts'
    );

    const row = await rowOf('On-call email');
    fireEvent.click(within(row).getByRole('switch'));

    expect(await within(row).findByRole('alert')).toHaveTextContent(
      'Refused with SECRETS_UNAVAILABLE.'
    );
    expect(within(row).getByRole('switch')).toBeChecked();
  });

  it('rereads the list when the channel was changed elsewhere', async () => {
    const api = apiWith({
      updateChannel: () => Promise.reject(refusal(409, 'VERSION_CONFLICT')),
    });
    const list = vi.spyOn(api.alerts, 'listChannels');
    renderDashboard(api, '/alerts');

    const row = await rowOf('On-call email');
    fireEvent.click(within(row).getByRole('switch'));

    expect(await within(row).findByRole('alert')).toHaveTextContent(
      'changed somewhere else'
    );
    await waitFor(() => {
      expect(list).toHaveBeenCalledTimes(2);
    });
  });

  it('deletes a channel only after confirmation', async () => {
    const api = apiWith();
    const remove = vi.spyOn(api.alerts, 'deleteChannel');
    renderDashboard(api, '/alerts');

    const row = await rowOf('Platform team');
    fireEvent.click(
      within(row).getByRole('button', { name: 'Delete Platform team' })
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(remove).not.toHaveBeenCalled();

    await confirmDelete('Platform team');
    await waitFor(() => {
      expect(screen.queryByText('Platform team')).not.toBeInTheDocument();
    });
    expect(remove).toHaveBeenCalledExactlyOnceWith('snk_standupless');
    expect(screen.getByTestId('channel-count')).toHaveTextContent('3 channels');
  });

  it('treats a channel that is already gone as deleted', async () => {
    renderDashboard(
      apiWith({
        deleteChannel: () => Promise.reject(refusal(404, 'NOT_FOUND')),
      }),
      '/alerts'
    );

    await confirmDelete('Platform team');

    await waitFor(() => {
      expect(screen.queryByText('Platform team')).not.toBeInTheDocument();
    });
  });

  it('keeps the confirmation open and says why when a delete fails', async () => {
    renderDashboard(
      apiWith({
        deleteChannel: () => Promise.reject(refusal(500, 'INTERNAL')),
      }),
      '/alerts'
    );

    await confirmDelete('Platform team');

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Refused with INTERNAL.'
    );
  });

  it('says what having no channels means', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'empty', delayMs: 0 }),
      '/alerts'
    );

    expect(
      await screen.findByText('No alert channels yet')
    ).toBeInTheDocument();
  });

  it('offers a retry when the channels cannot be read', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'error', delayMs: 0 }),
      '/alerts'
    );

    expect(await screen.findByTestId('state-error')).toHaveTextContent(
      'Alert channels are unavailable right now.'
    );
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
