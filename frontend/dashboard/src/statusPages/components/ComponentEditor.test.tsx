import { act, fireEvent, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import {
  invalidateQueries,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import type { StatusPageChange } from '../../api/statusPages';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { fixtureStatusPages } from '../../fixtures/fixtureStatusPages';
import { renderDashboard } from '../../test-utils';
import { statusPageKey } from '../queryKeys';
import { dropIndex } from './useDragReorder';

const storefront = fixtureStatusPages()[0]!;

/**
 * Opens the storefront's editor over the fixture source and records what it
 * saves.
 *
 * @returns The client and the changes sent, once the monitors are named.
 */
async function openEditor() {
  const base = createFixtureApi({ delayMs: 0 });
  const changes: StatusPageChange[] = [];
  const api: WatchlampApi = {
    ...base,
    statusPages: {
      ...base.statusPages,
      update: (pageId, change) => {
        changes.push(change);
        return base.statusPages.update(pageId, change);
      },
    },
  };
  renderDashboard(api, '/status-pages/page_storefront');
  await screen.findByRole('listitem', { name: 'Checkout API' });
  return { base, api, changes };
}

/**
 * The monitors in the editor, in order.
 *
 * @returns Their dashboard names.
 */
function shownOrder(): (string | null)[] {
  return within(screen.getByRole('list', { name: 'Components' }))
    .getAllByRole('listitem')
    .map((row) => row.getAttribute('aria-label'));
}

/**
 * The public name field of one monitor's component.
 *
 * @param monitor - The monitor's dashboard name.
 * @returns The field.
 */
function nameField(monitor: string): HTMLElement {
  return within(screen.getByRole('listitem', { name: monitor })).getByRole(
    'textbox',
    { name: 'Public name' }
  );
}

/** Presses Save. */
function save(): void {
  fireEvent.click(screen.getByRole('button', { name: 'Save components' }));
}

/**
 * Picks a monitor from the searchable list.
 *
 * @param query - The search text.
 * @param name - The option to pick.
 */
async function addMonitor(query: string, name: RegExp): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name: 'Add a monitor' }));
  fireEvent.change(
    await screen.findByRole('combobox', { name: 'Search monitors' }),
    { target: { value: query } }
  );
  fireEvent.click(screen.getByRole('option', { name }));
}

describe('ComponentEditor', () => {
  it('adds a monitor and never publishes its internal name', async () => {
    const { changes } = await openEditor();

    await addMonitor('payments', /Payments webhook receiver/);

    expect(shownOrder().at(-1)).toBe('Payments webhook receiver');
    const field = nameField('Payments webhook receiver');
    expect(field).toHaveValue('');
    const preview = screen.getByTestId('component-preview');
    expect(preview).not.toHaveTextContent('Payments webhook receiver');
    expect(preview).toHaveTextContent('Needs a public name');

    save();
    expect(changes).toEqual([]);
    expect(field).toHaveFocus();
    expect(field).toBeInvalid();

    fireEvent.change(field, { target: { value: 'Payments' } });
    save();

    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(changes).toEqual([
      {
        version: 1,
        components: [
          ...storefront.components,
          { monitor_id: 'mon_payments_webhook', name: 'Payments', group: null },
        ],
      },
    ]);
  });

  it('offers only monitors that are not on the page', async () => {
    await openEditor();

    fireEvent.click(screen.getByRole('button', { name: 'Add a monitor' }));
    fireEvent.change(
      await screen.findByRole('combobox', { name: 'Search monitors' }),
      { target: { value: 'checkout' } }
    );

    expect(screen.queryByRole('option')).not.toBeInTheDocument();
  });

  it('removes a component', async () => {
    const { changes } = await openEditor();

    fireEvent.click(screen.getByRole('button', { name: 'Remove Search' }));
    save();

    await screen.findByText('Saved.');
    expect(changes[0]?.components?.map(({ name }) => name)).toEqual([
      'Website',
      'Checkout',
      'Sign-in',
    ]);
  });

  it('reorders with the move buttons, keeping focus and saying where', async () => {
    const { changes } = await openEditor();
    const down = screen.getByRole('button', {
      name: 'Move Marketing site down',
    });
    down.focus();

    fireEvent.click(down);

    expect(shownOrder()).toEqual([
      'Checkout API',
      'Marketing site',
      'Search',
      'Auth service',
    ]);
    expect(
      screen.getByRole('button', { name: 'Move Marketing site down' })
    ).toHaveFocus();
    expect(
      screen.getByText('Marketing site is now 2 of 4.')
    ).toBeInTheDocument();

    save();
    await screen.findByText('Saved.');
    expect(changes[0]?.components?.[1]?.monitor_id).toBe('mon_marketing_site');
  });

  it('keeps the first component first', async () => {
    await openEditor();
    const up = screen.getByRole('button', { name: 'Move Marketing site up' });

    expect(up).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(up);

    expect(shownOrder()[0]).toBe('Marketing site');
  });

  it('previews groups as typed', async () => {
    await openEditor();

    fireEvent.change(
      within(screen.getByRole('listitem', { name: 'Auth service' })).getByRole(
        'combobox',
        { name: 'Group' }
      ),
      { target: { value: 'Shopping' } }
    );

    const preview = screen.getByTestId('component-preview');
    expect(preview).not.toHaveTextContent('Accounts');
    expect(preview).toHaveTextContent('ShoppingCheckoutProduct searchSign-in');
  });

  it('discards unsaved changes', async () => {
    await openEditor();
    fireEvent.change(nameField('Search'), { target: { value: 'Finder' } });

    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));

    expect(nameField('Search')).toHaveValue('Product search');
    expect(
      screen.getByRole('button', { name: 'Save components' })
    ).toBeDisabled();
  });

  it('keeps unsaved changes when a newer page is read', async () => {
    const { api } = await openEditor();
    fireEvent.change(nameField('Search'), { target: { value: 'Finder' } });

    act(() => {
      setPolledQueryData(statusPageKey(api.source, storefront.page_id), {
        ...storefront,
        version: 2,
        components: [],
        custom_domain_status: null,
      });
    });

    expect(nameField('Search')).toHaveValue('Finder');
  });

  it('saves unsaved changes over a version that left the components alone', async () => {
    const { base, api, changes } = await openEditor();
    fireEvent.change(nameField('Search'), { target: { value: 'Finder' } });
    await base.statusPages.update(storefront.page_id, {
      version: 1,
      custom_domain: 'status.example.org',
    });
    const latest = await base.statusPages.get(storefront.page_id);
    act(() => {
      setPolledQueryData(statusPageKey(api.source, storefront.page_id), latest);
    });

    save();

    expect(await screen.findByText('Saved.')).toBeInTheDocument();
    expect(changes[0]?.version).toBe(2);
    expect(screen.getByTestId('domain-state')).toHaveTextContent(
      'Waiting for DNS'
    );
  });

  it('shows a newer page when nothing is unsaved', async () => {
    const { base, api } = await openEditor();
    await base.statusPages.update(storefront.page_id, {
      version: 1,
      components: storefront.components.slice(0, 1),
    });

    act(() => {
      invalidateQueries(statusPageKey(api.source, storefront.page_id));
    });

    await screen.findByText('Example Store status');
    await expect.poll(() => shownOrder()).toEqual(['Marketing site']);
  });

  it('shows why a save failed and keeps the changes', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    renderDashboard(
      {
        ...base,
        statusPages: {
          ...base.statusPages,
          update: () =>
            Promise.reject(
              new ApiError({
                status: 503,
                statusText: 'Unavailable',
                method: 'PATCH',
                url: '/v1/status-pages/page_storefront',
                body: {
                  success: false,
                  status: 503,
                  error_code: 'SERVICE_UNAVAILABLE',
                  message: 'Try again shortly.',
                  request_id: 'test',
                },
              })
            ),
        },
      },
      '/status-pages/page_storefront'
    );
    await screen.findByRole('listitem', { name: 'Search' });
    fireEvent.change(nameField('Search'), { target: { value: 'Finder' } });

    save();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Try again shortly.'
    );
    expect(nameField('Search')).toHaveValue('Finder');
  });

  describe('when the page changed since it was read', () => {
    /**
     * Saves an edit after someone else removed every component but one.
     *
     * @returns The client and the changes the editor sent.
     */
    async function openConflict() {
      const opened = await openEditor();
      await opened.base.statusPages.update(storefront.page_id, {
        version: 1,
        components: storefront.components.slice(0, 1),
      });
      fireEvent.change(nameField('Search'), { target: { value: 'Finder' } });
      save();
      await screen.findByRole('alert');
      return opened;
    }

    it('says so and overwrites nothing', async () => {
      const { base } = await openConflict();

      expect(screen.getByRole('alert')).toHaveTextContent(
        'This status page changed while you were editing'
      );
      const stored = await base.statusPages.get(storefront.page_id);
      expect(stored.components).toHaveLength(1);
      expect(nameField('Search')).toHaveValue('Finder');
    });

    it('can load the current page', async () => {
      await openConflict();

      fireEvent.click(
        screen.getByRole('button', { name: 'Load the current page' })
      );

      expect(shownOrder()).toEqual(['Marketing site']);
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('can replace the current page on request', async () => {
      const { base, changes } = await openConflict();

      fireEvent.click(
        screen.getByRole('button', { name: 'Replace with my changes' })
      );

      await screen.findByText('Saved.');
      expect(changes.map(({ version }) => version)).toEqual([1, 2]);
      const stored = await base.statusPages.get(storefront.page_id);
      expect(stored.components[2]?.name).toBe('Finder');
    });
  });
});

describe('dropIndex', () => {
  it.each([
    [0, 5, 0],
    [0, 25, 1],
    [0, 99, 2],
    [2, 5, 0],
    [2, 15, 1],
    [1, 20, 1],
  ])('drops row %i at %i to land at %i', (from, y, expected) => {
    expect(dropIndex([10, 20, 30], from, y)).toBe(expected);
  });
});
