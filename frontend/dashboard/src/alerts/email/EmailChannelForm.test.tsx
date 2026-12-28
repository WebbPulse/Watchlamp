import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { fixtureError } from '../../fixtures/answers';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';

/** The fixture email channel's page. */
const EMAIL_PAGE = '/alerts/snk_oncall_email';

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

/**
 * Waits for a recipient's row.
 *
 * @param address - The recipient.
 * @returns The list item.
 */
async function recipientRow(address: string): Promise<HTMLElement> {
  const row = (await screen.findByText(address)).closest('li');
  if (row === null) {
    throw new Error(`${address} is not in a list`);
  }
  return row;
}

describe('adding an email channel', () => {
  it('opens from the Add channel menu', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts');

    fireEvent.keyDown(screen.getByRole('button', { name: 'Add channel' }), {
      key: 'Enter',
    });
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Email' }));

    expect(
      await screen.findByRole('heading', { name: 'Add Email channel' })
    ).toBeInTheDocument();
  });

  it('stores the recipients and shows them waiting for confirmation', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/email');

    type('Name', ' Night shift ');
    type('Add a recipient', 'first@example.com');
    press('Add');
    type('Add a recipient', 'second@example.com');
    press('Add channel');

    expect(
      await screen.findByRole('heading', { name: 'Night shift' })
    ).toBeInTheDocument();
    expect(create).toHaveBeenCalledExactlyOnceWith({
      name: 'Night shift',
      type: 'email',
      config: { recipients: ['first@example.com', 'second@example.com'] },
    });
    expect(await recipientRow('second@example.com')).toHaveTextContent(
      'Pending'
    );
  });

  it('asks for a name and a recipient before storing anything', () => {
    const api = createFixtureApi({ delayMs: 0 });
    const create = vi.spyOn(api.alerts, 'createChannel');
    renderDashboard(api, '/alerts/new/email');

    press('Add channel');

    expect(screen.getByText('Give the channel a name.')).toBeInTheDocument();
    expect(screen.getByText('Add at least one recipient.')).toBeInTheDocument();
    expect(screen.getByLabelText('Name')).toHaveFocus();
    expect(create).not.toHaveBeenCalled();
  });

  it('refuses an address that is not one', () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/new/email');

    type('Add a recipient', 'oncall');
    press('Add');

    expect(screen.getByText(/Enter one email address/)).toBeInTheDocument();
    expect(screen.getByLabelText('Add a recipient')).toHaveFocus();
    expect(screen.queryByRole('list', { name: 'Recipients' })).toBeNull();
  });

  it('shows the not found page for a kind with no form', () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/new/linear');

    expect(screen.queryByTestId('page-new-channel')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Name')).not.toBeInTheDocument();
  });
});

describe('editing an email channel', () => {
  it('shows which recipients confirmed and offers a resend to the others', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), EMAIL_PAGE);

    const confirmed = await recipientRow('oncall@example.com');
    const pending = await recipientRow('ops@example.com');

    expect(confirmed).toHaveTextContent('Confirmed');
    expect(
      within(confirmed).queryByRole('button', { name: /Resend/ })
    ).toBeNull();
    expect(pending).toHaveTextContent('Pending');
    expect(
      within(pending).getByRole('button', {
        name: 'Resend confirmation to ops@example.com',
      })
    ).toBeEnabled();
  });

  it('sends a confirmation again', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const resend = vi.spyOn(api.alerts, 'resendConfirmation');
    renderDashboard(api, EMAIL_PAGE);
    await recipientRow('ops@example.com');

    press('Resend confirmation to ops@example.com');

    expect(
      await screen.findByText('Confirmation email sent to ops@example.com.')
    ).toBeInTheDocument();
    expect(resend).toHaveBeenCalledExactlyOnceWith(
      'snk_oncall_email',
      'ops@example.com'
    );
  });

  it('says why a confirmation was not sent', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    vi.spyOn(api.alerts, 'resendConfirmation').mockRejectedValue(
      fixtureError({
        status: 429,
        code: 'EMAIL_CAP_REACHED',
        message: "The org's daily email allowance is spent.",
        path: '/resend',
      })
    );
    renderDashboard(api, EMAIL_PAGE);
    await recipientRow('ops@example.com');

    press('Resend confirmation to ops@example.com');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'daily email allowance is spent'
    );
  });

  it('saves the changed recipients against the version it read', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const update = vi.spyOn(api.alerts, 'updateChannel');
    renderDashboard(api, EMAIL_PAGE);
    await recipientRow('ops@example.com');

    press('Remove ops@example.com');
    type('Add a recipient', 'new@example.com');
    press('Add');
    expect(await recipientRow('new@example.com')).toHaveTextContent(
      'Not saved'
    );
    press('Save changes');

    expect(await screen.findByText('Changes saved.')).toBeInTheDocument();
    expect(update).toHaveBeenCalledExactlyOnceWith('snk_oncall_email', {
      version: 1,
      name: 'On-call email',
      config: { recipients: ['oncall@example.com', 'new@example.com'] },
    });
    expect(await recipientRow('new@example.com')).toHaveTextContent('Pending');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('does not overwrite a change made elsewhere, and can load it', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    renderDashboard(api, EMAIL_PAGE);
    await recipientRow('ops@example.com');
    await api.alerts.updateChannel('snk_oncall_email', {
      version: 1,
      name: 'Renamed elsewhere',
    });

    type('Name', 'Mine');
    press('Save changes');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'changed somewhere else'
    );
    press('Load latest version');

    await waitFor(() => {
      expect(screen.getByLabelText('Name')).toHaveValue('Renamed elsewhere');
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says so when the channel does not exist', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/snk_gone');

    expect(await screen.findByText('Channel not found')).toBeInTheDocument();
  });

  it('offers no form for a kind it cannot edit', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/alerts/snk_linear');

    expect(
      await screen.findByText(/Linear channels cannot be edited here/)
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Name')).not.toBeInTheDocument();
  });
});
