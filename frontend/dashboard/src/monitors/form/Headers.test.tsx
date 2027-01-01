import { fireEvent, screen, waitFor } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import type { Monitor } from '../../api/schemas';
import { createFixtureApi, fixtureMonitors } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import { editMonitorPath, NEW_MONITOR_PATH } from '../paths';
import { REDACTED } from './headerRows';

const MONITOR = fixtureMonitors().find(
  ({ check }) => 'Authorization' in check.headers
)!;

/**
 * Opens the edit form of the fixture monitor that has a stored header.
 *
 * @param answered - What the API answers as the header's value.
 * @returns The spy on the client's updates.
 */
async function openEdit(answered = REDACTED) {
  const fixture = createFixtureApi({ delayMs: 0 });
  const monitor: Monitor = {
    ...MONITOR,
    check: { ...MONITOR.check, headers: { Authorization: answered } },
  };
  const api: WatchlampApi = {
    ...fixture,
    getMonitor: () => Promise.resolve(monitor),
  };
  const update = vi.spyOn(api.monitorChanges, 'update');
  renderDashboard(api, editMonitorPath(MONITOR.monitor_id));
  await screen.findByText('Value set');
  return update;
}

/**
 * Clicks a button by its name.
 *
 * @param name - The name.
 */
function press(name: string): void {
  fireEvent.click(screen.getByRole('button', { name }));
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
 * The headers the last save sent.
 *
 * @param update - The spy on the updates.
 * @returns The headers, or undefined when the check was not sent.
 */
async function sentHeaders(
  update: Awaited<ReturnType<typeof openEdit>>
): Promise<Record<string, string> | undefined> {
  await waitFor(() => {
    expect(update).toHaveBeenCalledOnce();
  });
  return update.mock.lastCall?.[1].check?.headers;
}

describe('request headers', () => {
  it('shows a stored header by name and never what the API answered', async () => {
    await openEdit('Bearer leaked');

    expect(screen.getByText('Authorization')).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain('leaked');
    press('Replace Authorization');
    const input = screen.getByLabelText(/^New value for Authorization/);
    expect(input).toHaveValue('');
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute('type', 'password');
  });

  it('sends no headers when only the name of the monitor changed', async () => {
    const update = await openEdit();

    fill(/^Name/, 'Renamed');
    press('Save changes');

    expect(await sentHeaders(update)).toBeUndefined();
  });

  it('sends a replaced value once and then forgets it', async () => {
    const update = await openEdit();

    press('Replace Authorization');
    fill(/^New value for Authorization/, 'Bearer new');
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: 'Bearer new' });
    expect(await screen.findByText('Value set')).toBeInTheDocument();
    expect(
      screen.queryByLabelText(/^New value for Authorization/)
    ).not.toBeInTheDocument();
  });

  it('goes back to the stored value', async () => {
    const update = await openEdit();

    press('Replace Authorization');
    fill(/^New value for Authorization/, 'typo');
    press('Keep the current value of Authorization');
    expect(
      screen.getByRole('button', { name: 'Replace Authorization' })
    ).toHaveFocus();
    fill(/^Timeout/, '9000');
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: REDACTED });
  });

  it('removes a stored header', async () => {
    const update = await openEdit();

    press('Remove Authorization');
    expect(screen.getByRole('button', { name: 'Add header' })).toHaveFocus();
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({});
  });

  it.each([
    ['scheme', (url: URL) => `http://${url.host}${url.pathname}`],
    ['host', (url: URL) => `https://other.example.com${url.pathname}`],
    ['port', (url: URL) => `https://${url.hostname}:8443${url.pathname}`],
  ])(
    'asks for a new value as soon as the %s changes, and holds the save',
    async (_part, move) => {
      const update = await openEdit();
      const url = move(new URL(MONITOR.check.url));

      fill(/^URL/, url);

      expect(screen.queryByText('Value set')).not.toBeInTheDocument();
      expect(
        screen.getByText('Needs a new value, or remove the header.')
      ).toBeInTheDocument();
      expect(
        screen.getByText(/saved header values are not kept/)
      ).toBeInTheDocument();
      press('Save changes');
      expect(
        screen.getByText('Enter a new value or remove this header.')
      ).toBeInTheDocument();
      expect(
        screen.getByLabelText(/^New value for Authorization/)
      ).toHaveFocus();
      expect(update).not.toHaveBeenCalled();

      fill(/^New value for Authorization/, 'Bearer new');
      press('Save changes');

      expect(await sentHeaders(update)).toEqual({
        Authorization: 'Bearer new',
      });
    }
  );

  it('saves a new origin once the stored header is removed', async () => {
    const update = await openEdit();

    fill(/^URL/, 'https://other.example.com/health');
    press('Remove Authorization');
    expect(
      screen.queryByText(/saved header values are not kept/)
    ).not.toBeInTheDocument();
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({});
  });

  it('keeps the stored value once the URL is back on its origin', async () => {
    const update = await openEdit();

    fill(/^URL/, 'https://other.example.com/health');
    fill(/^New value for Authorization/, 'Bearer for the other host');
    fill(/^URL/, MONITOR.check.url);

    expect(screen.getByText('Value set')).toBeInTheDocument();
    expect(
      screen.queryByText(/saved header values are not kept/)
    ).not.toBeInTheDocument();
    fill(/^Timeout/, '9000');
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: REDACTED });
  });

  it('never sends a value typed for another host to the original one', async () => {
    const update = await openEdit();

    press('Replace Authorization');
    fill(/^URL/, 'https://other.example.com/health');
    fill(/^New value for Authorization/, 'Bearer for the other host');
    fill(/^URL/, MONITOR.check.url);

    expect(screen.getByText('Value set')).toBeInTheDocument();
    fill(/^Timeout/, '9000');
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: REDACTED });
  });

  it.each([MONITOR.check.url, 'https://first.example.com/health'])(
    'asks again when the value was typed for %s and the URL moved on',
    async (typedFor) => {
      const update = await openEdit();

      press('Replace Authorization');
      fill(/^URL/, typedFor);
      fill(/^New value for Authorization/, 'Bearer for that host');
      fill(/^URL/, 'https://second.example.com/health');

      expect(screen.getByLabelText(/^New value for Authorization/)).toHaveValue(
        ''
      );
      press('Save changes');
      expect(
        screen.getByText('Enter a new value or remove this header.')
      ).toBeInTheDocument();
      expect(update).not.toHaveBeenCalled();
    }
  );

  it('keeps a value that was replaced before the URL moved and came back', async () => {
    const update = await openEdit();

    press('Replace Authorization');
    fill(/^New value for Authorization/, 'Bearer new');
    fill(/^URL/, 'https://other.example.com/health');
    expect(
      screen.queryByRole('button', {
        name: 'Keep the current value of Authorization',
      })
    ).not.toBeInTheDocument();
    fill(/^URL/, MONITOR.check.url);
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: 'Bearer new' });
  });

  it('asks for nothing when the origin is the same', async () => {
    const update = await openEdit();
    const { hostname } = new URL(MONITOR.check.url);
    const url = `HTTPS://${hostname.toUpperCase()}:443/other?deep=1`;

    fill(/^URL/, url);

    expect(screen.getByText('Value set')).toBeInTheDocument();
    press('Save changes');

    expect(await sentHeaders(update)).toEqual({ Authorization: REDACTED });
  });

  it('adds a header to a new monitor, once it is complete', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.monitorChanges, 'create');
    renderDashboard(api, NEW_MONITOR_PATH);
    fill(/^Name/, 'Search API');
    fill(/^URL/, 'https://search.example.com/health');

    press('Add header');
    expect(screen.getByLabelText(/^Header/)).toHaveFocus();
    press('Create monitor');
    expect(screen.getByText('Enter a header name.')).toBeInTheDocument();
    fill(/^Header/, 'X-Api-Key');
    press('Create monitor');
    expect(screen.getByText('Enter a value.')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Value/)).toHaveFocus();
    expect(create).not.toHaveBeenCalled();

    fill(/^Value/, 'k-1');
    press('Create monitor');

    await screen.findByRole('heading', { name: 'Search API' });
    expect(create.mock.lastCall?.[0].check.headers).toEqual({
      'X-Api-Key': 'k-1',
    });
  });

  it('says why the API refused the headers until they change', async () => {
    const update = await openEdit();
    update.mockRejectedValue(
      new ApiError({
        status: 422,
        statusText: 'Unprocessable',
        method: 'PATCH',
        url: '/v1/monitors',
        body: {
          success: false,
          message: 'Refused.',
          error_code: 'VALIDATION_ERROR',
          details: [
            { field: 'check.headers', message: 'Value error, not allowed' },
          ],
        },
      })
    );
    press('Remove Authorization');
    press('Save changes');

    expect(await screen.findByText('Not allowed.')).toBeInTheDocument();
    press('Add header');
    expect(screen.queryByText('Not allowed.')).not.toBeInTheDocument();
  });
});
