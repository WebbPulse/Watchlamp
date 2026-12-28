import { fireEvent, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import { INCIDENTS_PATH, NEW_INCIDENT_PATH } from '../paths';

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

/**
 * Types into a text field.
 *
 * @param name - The field's name.
 * @param value - The text.
 */
function fill(name: RegExp, value: string): void {
  fireEvent.change(screen.getByRole('textbox', { name }), {
    target: { value },
  });
}

/**
 * Chooses an option of a select.
 *
 * @param select - The select's name.
 * @param option - The option's name.
 */
async function choose(select: string, option: string): Promise<void> {
  fireEvent.keyDown(screen.getByRole('combobox', { name: select }), {
    key: 'Enter',
  });
  fireEvent.keyDown(await screen.findByRole('option', { name: option }), {
    key: 'Enter',
  });
}

/** Submits the form. */
function submit(): void {
  fireEvent.click(screen.getByRole('button', { name: 'Declare incident' }));
}

describe('NewIncidentPage', () => {
  it('declares an incident and opens it', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const declare = vi.spyOn(api.incidents, 'declare');
    renderDashboard(api, INCIDENTS_PATH);

    fireEvent.click(
      await screen.findByRole('link', { name: 'Declare incident' })
    );
    fill(/^Title/, ' Sign-in fails ');
    fill(/^First update/, 'We are on it.');
    await choose('Severity', 'Critical');
    await choose('Status', 'Identified');
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Search' }));
    submit();

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Sign-in fails' })
    ).toBeVisible();
    expect(declare).toHaveBeenCalledExactlyOnceWith({
      title: 'Sign-in fails',
      severity: 'critical',
      status: 'identified',
      body: 'We are on it.',
      components: ['mon_search'],
    });
    const list = await screen.findByRole('list', { name: 'Updates' });
    expect(within(list).getByText('We are on it.')).toBeVisible();
    expect(screen.getByText('Declared manually')).toBeVisible();
  });

  it('offers no resolved status', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), NEW_INCIDENT_PATH);

    fireEvent.keyDown(await screen.findByRole('combobox', { name: 'Status' }), {
      key: 'Enter',
    });

    expect(await screen.findAllByRole('option')).toHaveLength(3);
    expect(screen.queryByRole('option', { name: 'Resolved' })).toBeNull();
  });

  it('filters the components it offers', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), NEW_INCIDENT_PATH);
    await screen.findByRole('checkbox', { name: 'Search' });

    fireEvent.change(
      screen.getByRole('searchbox', { name: 'Filter components' }),
      { target: { value: 'auth' } }
    );

    expect(
      screen.getByRole('checkbox', { name: 'Auth service' })
    ).toBeVisible();
    expect(screen.queryByRole('checkbox', { name: 'Search' })).toBeNull();
  });

  it('sends nothing until the title and update are written', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const declare = vi.spyOn(api.incidents, 'declare');
    renderDashboard(api, NEW_INCIDENT_PATH);
    await screen.findByRole('heading', { name: 'Declare an incident' });

    submit();

    expect(screen.getByText('Enter a title.')).toBeVisible();
    expect(screen.getByText('Write the first update.')).toBeVisible();
    expect(screen.getByRole('textbox', { name: /^Title/ })).toHaveFocus();
    fill(/^Title/, 'Sign-in fails');
    expect(screen.queryByText('Enter a title.')).toBeNull();
    expect(declare).not.toHaveBeenCalled();
  });

  it('keeps what was typed when the API refuses it', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    vi.spyOn(api.incidents, 'declare').mockRejectedValue(
      new ApiError({
        status: 503,
        statusText: 'Unavailable',
        method: 'POST',
        url: '/v1/incidents',
        body: {
          success: false,
          message: 'Incidents are unavailable right now.',
          error_code: 'SERVICE_UNAVAILABLE',
        },
      })
    );
    renderDashboard(api, NEW_INCIDENT_PATH);
    await screen.findByRole('heading', { name: 'Declare an incident' });
    fill(/^Title/, 'Sign-in fails');
    fill(/^First update/, 'We are on it.');

    submit();

    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.getByRole('textbox', { name: /^Title/ })).toHaveValue(
      'Sign-in fails'
    );
    expect(
      screen.getByRole('button', { name: 'Declare incident' })
    ).toBeEnabled();
  });
});
