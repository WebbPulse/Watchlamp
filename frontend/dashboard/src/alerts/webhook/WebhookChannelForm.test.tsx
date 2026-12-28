import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { fixtureError } from '../../fixtures/answers';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';

/** The fixture webhook channel's page. */
const WEBHOOK_PAGE = '/alerts/snk_incident_webhook';

/** A URL carrying a token, which must never be shown once saved. */
const HOOK_URL = 'https://hooks.example.com/in/token-in-the-path';

/** A signing secret, which must never be shown once saved. */
const SIGNING_SECRET = 'a signing secret for tests';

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

/** Expects neither secret anywhere in the page, inputs included. */
function expectNoSecretOnPage(): void {
  const typed = Array.from(document.querySelectorAll('input'), (input) => [
    input.value,
    input.defaultValue,
  ]);
  const page = JSON.stringify([document.body.innerHTML, typed]);
  expect(page).not.toContain('token-in-the-path');
  expect(page).not.toContain(SIGNING_SECRET);
}

describe('adding a webhook channel', () => {
  it('sends the URL and secret once, then shows only that they are set', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/webhook');

    type('Name', 'Pager');
    type('URL', ` ${HOOK_URL} `);
    type('Signing secret', SIGNING_SECRET);
    press('Add channel');

    expect(
      await screen.findByRole('button', { name: 'Replace URL' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Replace Signing secret' })
    ).toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith({
      name: 'Pager',
      type: 'webhook',
      config: { url: HOOK_URL, secret: SIGNING_SECRET },
    });
    expectNoSecretOnPage();
  });

  it('hides the secret while it is typed', () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/new/webhook');

    expect(screen.getByLabelText('Signing secret')).toHaveAttribute(
      'type',
      'password'
    );
  });

  it('needs both, and focuses the first that is missing', () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/webhook');

    type('Name', 'Pager');
    press('Add channel');

    expect(screen.getByText(/Enter the URL/)).toBeInTheDocument();
    expect(screen.getByText('Use 16 to 256 characters.')).toBeInTheDocument();
    expect(screen.getByLabelText('URL')).toHaveFocus();
    expect(create).not.toHaveBeenCalled();
  });

  it('shows why the API refused the target', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    vi.spyOn(api.alerts, 'createChannel').mockRejectedValue(
      fixtureError({
        status: 422,
        code: 'TARGET_REJECTED',
        message: 'The address is not public.',
        path: '/v1/alert-sinks',
        method: 'POST',
      })
    );
    renderDashboard(api, '/alerts/new/webhook');

    type('Name', 'Pager');
    type('URL', HOOK_URL);
    type('Signing secret', SIGNING_SECRET);
    press('Add channel');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The address is not public.'
    );
  });

  it('links to how a signature is verified', () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/new/webhook');

    expect(
      screen.getByRole('link', { name: 'how to verify a signature' })
    ).toHaveAttribute(
      'href',
      'https://github.com/WebbPulse/Watchlamp#verifying-webhook-signatures'
    );
  });
});

describe('editing a webhook channel', () => {
  it('sends no setting when only the name changes', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, WEBHOOK_PAGE);
    await screen.findByRole('button', { name: 'Replace URL' });

    type('Name', 'Renamed');
    press('Save changes');

    expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
    expect(update).toHaveBeenCalledExactlyOnceWith('snk_incident_webhook', {
      version: 4,
      name: 'Renamed',
    });
  });

  it('sends only the replaced secret and forgets it once saved', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, WEBHOOK_PAGE);
    fireEvent.click(
      await screen.findByRole('button', { name: 'Replace Signing secret' })
    );
    expect(screen.getByLabelText('Signing secret')).toHaveFocus();
    expect(screen.getByLabelText('Signing secret')).toHaveValue('');

    type('Signing secret', SIGNING_SECRET);
    press('Save changes');

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: 'Replace Signing secret' })
      ).toBeInTheDocument();
    });
    expect(update).toHaveBeenCalledExactlyOnceWith('snk_incident_webhook', {
      version: 4,
      name: 'Incident webhook',
      config: { secret: SIGNING_SECRET },
    });
    expectNoSecretOnPage();
  });

  it('drops a replacement that is given up', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, WEBHOOK_PAGE);
    fireEvent.click(await screen.findByRole('button', { name: 'Replace URL' }));
    type('URL', HOOK_URL);

    press('Keep the current URL');

    expect(screen.getByRole('button', { name: 'Replace URL' })).toHaveFocus();
    expectNoSecretOnPage();
    press('Save changes');
    expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
    expect(update.mock.calls[0]?.[1]).not.toHaveProperty('config');
  });

  it('refuses an empty replacement', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, WEBHOOK_PAGE);
    fireEvent.click(await screen.findByRole('button', { name: 'Replace URL' }));

    press('Save changes');

    expect(screen.getByText(/Enter the URL/)).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });
});
