import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import type { IncidentsApi } from '../api';
import { incidentPath } from '../paths';
import type { Incident, IncidentUpdate } from '../schemas';

/** An open incident a monitor detected, still being investigated. */
const OPEN_ID = 'inc_payments_webhook';

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

/**
 * The fixture client with some incident calls replaced.
 *
 * @param incidents - The replacements.
 * @returns The client.
 */
function apiWith(incidents: Partial<IncidentsApi> = {}): WatchlampApi {
  const api = createFixtureApi({ delayMs: 0 });
  return { ...api, incidents: { ...api.incidents, ...incidents } };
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
    url: '/v1/incidents',
    body: {
      success: false,
      message: `Refused with ${code}.`,
      error_code: code,
    },
  });
}

/**
 * Types an update.
 *
 * @param body - The text.
 */
async function write(body: string): Promise<void> {
  fireEvent.change(await screen.findByRole('textbox', { name: /^Update/ }), {
    target: { value: body },
  });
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
 * The timeline's entries as text, top to bottom.
 *
 * @returns The entries' text.
 */
async function timeline(): Promise<readonly string[]> {
  const list = await screen.findByRole('list', { name: 'Updates' });
  return within(list)
    .getAllByRole('listitem')
    .map((entry) => entry.textContent);
}

/**
 * Posts an update as somebody else would, moving the incident on.
 *
 * @param api - The client to post through.
 * @param status - Where the update leaves the incident.
 */
async function postElsewhere(
  api: WatchlampApi,
  status: Incident['status']
): Promise<void> {
  const { version } = await api.incidents.get(OPEN_ID);
  await api.incidents.postUpdate(OPEN_ID, {
    status,
    body: 'From someone else.',
    version,
  });
}

describe('reading an incident', () => {
  it('shows its facts and links its monitor', async () => {
    renderDashboard(apiWith(), incidentPath(OPEN_ID));

    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Payments webhook receiver is down',
      })
    ).toBeVisible();
    expect(screen.getByText('Critical')).toBeVisible();
    const details = screen.getByRole('region', { name: 'Details' });
    const links = await within(details).findAllByRole('link', {
      name: /payments webhook/i,
    });
    expect(links[0]).toHaveAttribute('href', '/monitors/mon_payments_webhook');
    expect(within(details).queryByText('Resolved')).toBeNull();
  });

  it('says when it was declared by hand', async () => {
    renderDashboard(apiWith(), incidentPath('inc_sign_in_errors'));

    expect(await screen.findByText('Declared manually')).toBeVisible();
  });

  it('lists its updates newest first', async () => {
    renderDashboard(apiWith(), incidentPath('inc_search_slow'));

    const entries = await timeline();
    expect(entries).toHaveLength(2);
    expect(entries[0]).toMatch(/^Identified.*We found the cause/);
    expect(entries[1]).toMatch(/^Investigating.*We are looking into this/s);
  });

  it('shows an update as text, never as markup or a link', async () => {
    const update: IncidentUpdate = {
      update_id: 'upd_1',
      incident_id: OPEN_ID,
      org_id: 'org_fixture',
      status: 'investigating',
      body: '&lt;img src=x&gt; &amp;lt; <b>raw</b> [here](javascript:alert(1))',
      posted_at: '2026-12-26T21:42:00Z',
    };
    const updates = vi.fn<IncidentsApi['updates']>().mockResolvedValue({
      items: [update],
      next_cursor: null,
      total: 1,
      total_is_lower_bound: false,
    });
    renderDashboard(apiWith({ updates }), incidentPath(OPEN_ID));

    const list = await screen.findByRole('list', { name: 'Updates' });
    expect(list).toHaveTextContent(
      '<img src=x> &lt; <b>raw</b> [here](javascript:alert(1))'
    );
    expect(list.querySelector('img, b, a')).toBeNull();
  });

  it('says when there is no such incident', async () => {
    renderDashboard(apiWith(), incidentPath('inc_missing'));

    expect(await screen.findByText('Incident not found')).toBeVisible();
  });

  it('retries a failed read', async () => {
    const working = apiWith();
    const get = vi
      .fn<IncidentsApi['get']>()
      .mockRejectedValueOnce(refusal(503, 'SERVICE_UNAVAILABLE'))
      .mockImplementation((id, options) => working.incidents.get(id, options));
    renderDashboard(apiWith({ get }), incidentPath(OPEN_ID));

    fireEvent.click(
      await screen.findByRole('button', { name: /retry|again/i })
    );

    expect(
      await screen.findByRole('heading', { level: 1, name: /Payments/ })
    ).toBeVisible();
  });
});

describe('posting an update', () => {
  it('sends the chosen status and shows it on top of the timeline', async () => {
    const api = apiWith();
    const postUpdate = vi.spyOn(api.incidents, 'postUpdate');
    renderDashboard(api, incidentPath(OPEN_ID));

    await write('  The queue is stuck.  ');
    fireEvent.keyDown(screen.getByRole('combobox', { name: 'Status' }), {
      key: 'Enter',
    });
    fireEvent.keyDown(
      await screen.findByRole('option', { name: 'Identified' }),
      {
        key: 'Enter',
      }
    );
    press('Post update');

    expect(await screen.findByText('Update posted.')).toBeVisible();
    expect(postUpdate).toHaveBeenCalledExactlyOnceWith(OPEN_ID, {
      status: 'identified',
      body: 'The queue is stuck.',
      version: 1,
    });
    await waitFor(async () => {
      expect((await timeline())[0]).toMatch(/^Identified.*The queue is stuck/);
    });
    expect(screen.getByRole('textbox', { name: /^Update/ })).toHaveValue('');
  });

  it('asks for text before sending', async () => {
    const postUpdate = vi.fn<IncidentsApi['postUpdate']>();
    renderDashboard(apiWith({ postUpdate }), incidentPath(OPEN_ID));

    await write('   ');
    press('Post update');

    expect(screen.getByText('Write an update.')).toBeVisible();
    expect(screen.getByRole('textbox', { name: /^Update/ })).toHaveFocus();
    expect(postUpdate).not.toHaveBeenCalled();
  });

  it('keeps the text after a failure', async () => {
    const postUpdate = vi
      .fn<IncidentsApi['postUpdate']>()
      .mockRejectedValue(refusal(503, 'SERVICE_UNAVAILABLE'));
    renderDashboard(apiWith({ postUpdate }), incidentPath(OPEN_ID));

    await write('Still looking.');
    press('Post update');

    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.getByRole('textbox', { name: /^Update/ })).toHaveValue(
      'Still looking.'
    );
    expect(screen.queryByRole('button', { name: 'Load latest' })).toBeNull();
  });

  it('keeps the text on a stale version and posts after loading the latest', async () => {
    const api = apiWith();
    renderDashboard(api, incidentPath(OPEN_ID));
    await write('Restarting the workers.');
    await postElsewhere(api, 'monitoring');

    press('Post update');
    fireEvent.click(await screen.findByRole('button', { name: 'Load latest' }));

    expect(await screen.findByText('Loaded the latest version.')).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'Status' })).toHaveTextContent(
      'Monitoring'
    );
    press('Post update');
    expect(await screen.findByText('Update posted.')).toBeVisible();
    await waitFor(async () => {
      const entries = await timeline();
      expect(entries[0]).toMatch(/^Monitoring.*Restarting the workers/);
      expect(entries[1]).toMatch(/From someone else/);
    });
  });
});

describe('resolving an incident', () => {
  it('preselects resolved, then takes no more updates', async () => {
    renderDashboard(apiWith(), incidentPath(OPEN_ID));
    await screen.findByRole('list', { name: 'Updates' });

    press('Resolve');
    expect(screen.getByRole('textbox', { name: /^Update/ })).toHaveFocus();
    await write('Webhooks are flowing again.');
    press('Post and resolve');

    expect(await screen.findByText('Incident resolved.')).toBeVisible();
    expect(screen.getByText(/takes no more updates/)).toBeVisible();
    expect(screen.queryByRole('textbox', { name: /^Update/ })).toBeNull();
    const details = screen.getByRole('region', { name: 'Details' });
    expect(within(details).getByText('Resolved')).toBeVisible();
  });

  it('keeps unsent text readable when someone else resolves it', async () => {
    const api = apiWith();
    renderDashboard(api, incidentPath(OPEN_ID));
    await write('Half a thought.');
    await postElsewhere(api, 'resolved');

    press('Post update');
    fireEvent.click(await screen.findByRole('button', { name: 'Load latest' }));

    expect(await screen.findByText(/takes no more updates/)).toBeVisible();
    expect(screen.getByRole('textbox', { name: /^Update/ })).toHaveValue(
      'Half a thought.'
    );
    expect(screen.queryByRole('button', { name: /^Post/ })).toBeNull();
  });
});
