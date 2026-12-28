import { fireEvent, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';

/** An integration key, which must never be shown once saved. */
const INTEGRATION_KEY = 'integration-key-for-tests';

/**
 * Types into a field.
 *
 * @param label - The field's label.
 * @param value - What to type.
 */
function type(label: string, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

/**
 * Presses a button.
 *
 * @param name - The button's name.
 */
function press(name: string): void {
  fireEvent.click(screen.getByRole('button', { name }));
}

/** Expects the key nowhere in the page, inputs included. */
function expectNoKeyOnPage(): void {
  const typed = Array.from(
    document.querySelectorAll('input'),
    (input) => input.value
  );
  expect(JSON.stringify([document.body.innerHTML, typed])).not.toContain(
    INTEGRATION_KEY
  );
}

describe('adding a Standupless channel', () => {
  it('sends the key once, then shows only that it is set', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/standupless');
    expect(screen.getByLabelText('Integration key')).toHaveAttribute(
      'type',
      'password'
    );

    type('Name', 'On-call');
    type('Integration key', `${INTEGRATION_KEY}\n`);
    press('Add channel');

    expect(
      await screen.findByRole('button', { name: 'Replace Integration key' })
    ).toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith({
      name: 'On-call',
      type: 'standupless',
      config: { integration_key: INTEGRATION_KEY },
    });
    expectNoKeyOnPage();
  });

  it('needs a key and says where it comes from', () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/standupless');

    type('Name', 'On-call');
    press('Add channel');

    expect(screen.getByText('Enter the integration key.')).toBeInTheDocument();
    expect(screen.getByLabelText('Integration key')).toHaveFocus();
    expect(
      screen.getByText(/alert integration on the Standupless team/)
    ).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });
});

describe('editing a Standupless channel', () => {
  it('leaves the key out when only the name changes', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, '/alerts/snk_standupless');
    await screen.findByRole('button', { name: 'Replace Integration key' });

    type('Name', 'Renamed');
    press('Save changes');

    expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
    expect(update.mock.calls[0]?.[1]).toEqual({ version: 1, name: 'Renamed' });
  });

  it('sends a replaced key and forgets it once saved', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, '/alerts/snk_standupless');
    fireEvent.click(
      await screen.findByRole('button', { name: 'Replace Integration key' })
    );

    type('Integration key', INTEGRATION_KEY);
    press('Save changes');

    expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Replace Integration key' })
    ).toBeInTheDocument();
    expect(update.mock.calls[0]?.[1]).toHaveProperty('config', {
      integration_key: INTEGRATION_KEY,
    });
    expectNoKeyOnPage();
  });
});
