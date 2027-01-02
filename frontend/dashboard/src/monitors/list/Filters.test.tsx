import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createStubAuthClient } from '@webbpulse/auth/testing';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import type { MonitorListOptions, WatchlampApi } from '../../api/client';
import { App } from '../../App';
import { createFixtureApi, fixtureMonitors } from '../../fixtures/fixtureApi';
import type { FixtureApiOptions } from '../../fixtures/fixtureApi';
import { TEST_API_BASE_URL } from '../../test-utils';

/**
 * Shows the address the dashboard is at, and leaves for another filtered list.
 *
 * @returns The probe.
 */
function AddressProbe() {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="address">{pathname + search}</output>
      <button
        type="button"
        onClick={() => {
          void navigate('/monitors?q=docs');
        }}
      >
        Leave for docs
      </button>
    </>
  );
}

/**
 * Opens the dashboard at a path and records what the list asks for.
 *
 * @param path - The path to open.
 * @param options - The fixture data to answer with.
 * @returns The options of each list read, in order.
 */
function openAt(
  path: string,
  options: FixtureApiOptions = {}
): MonitorListOptions[] {
  const reads: MonitorListOptions[] = [];
  const fixtures = createFixtureApi({ delayMs: 0, ...options });
  const api: WatchlampApi = {
    ...fixtures,
    listMonitors: (list = {}) => {
      reads.push(list);
      return fixtures.listMonitors(list);
    },
  };
  render(
    <MemoryRouter initialEntries={[path]}>
      <App
        api={api}
        auth={createStubAuthClient<unknown>({ user: null })}
        apiBaseUrl={TEST_API_BASE_URL}
      />
      <AddressProbe />
    </MemoryRouter>
  );
  return reads;
}

/**
 * Counts the fixture monitors in a state.
 *
 * @param state - The state.
 * @returns How many there are.
 */
function countIn(state: string): number {
  return fixtureMonitors().filter((monitor) => monitor.state === state).length;
}

describe('the monitor list filters', () => {
  it.each([
    ['Down', 'down'],
    ['Degraded', 'degraded'],
    ['Up', 'up'],
    ['Paused', 'paused'],
  ])(
    'shows the total of %s monitors and keeps it in the address',
    async (label, state) => {
      openAt('/monitors');

      fireEvent.click(await screen.findByRole('button', { name: label }));

      const total = countIn(state);
      await waitFor(() => {
        expect(screen.getByTestId('monitor-count')).toHaveTextContent(
          `${String(total)} ${total === 1 ? 'monitor' : 'monitors'}`
        );
      });
      expect(screen.getByTestId('address')).toHaveTextContent(
        `/monitors?state=${state}`
      );
      expect(screen.getByRole('button', { name: label })).toHaveAttribute(
        'aria-pressed',
        'true'
      );
    }
  );

  it('opens filtered from the address, asking the API and not the page', async () => {
    const reads = openAt('/monitors?state=up&q=checkout%20api');

    expect(
      await screen.findByRole('link', { name: 'Checkout API' })
    ).toBeInTheDocument();
    expect(screen.getByRole('searchbox')).toHaveValue('checkout api');
    expect(reads).toHaveLength(1);
    expect(reads[0]).toMatchObject({ states: ['up'], search: 'checkout api' });
  });

  it('searches once, after typing pauses', async () => {
    const reads = openAt('/monitors?state=up');
    const box = await screen.findByRole('searchbox');
    await screen.findByTestId('monitor-count');

    for (const value of ['c', 'check', 'checkout api ']) {
      fireEvent.change(box, { target: { value } });
    }
    expect(screen.getByTestId('address')).toHaveTextContent(
      /^\/monitors\?state=up$/
    );

    await waitFor(() => {
      expect(screen.getByTestId('address')).toHaveTextContent(
        '/monitors?state=up&q=checkout+api'
      );
    });
    await screen.findByTestId('monitor-count');
    expect(
      reads.map((read) => read.search).filter((search) => search !== '')
    ).toEqual(['checkout api']);
    expect(box).toHaveValue('checkout api ');
  });

  it('keeps a search being typed when a chip is pressed', async () => {
    openAt('/monitors');
    const box = await screen.findByRole('searchbox');

    fireEvent.change(box, { target: { value: 'checkout' } });
    fireEvent.click(screen.getByRole('button', { name: 'Up' }));

    await waitFor(() => {
      expect(screen.getByTestId('address')).toHaveTextContent(
        '/monitors?state=up&q=checkout'
      );
    });
  });

  it('takes on a search that changed elsewhere', async () => {
    openAt('/monitors?q=checkout');
    const box = await screen.findByRole('searchbox');

    fireEvent.click(screen.getByRole('button', { name: 'Leave for docs' }));

    await waitFor(() => {
      expect(box).toHaveValue('docs');
    });
    expect(screen.getByTestId('address')).toHaveTextContent('/monitors?q=docs');
  });

  it('says nothing matches rather than that there are no monitors', async () => {
    openAt('/monitors?q=nothing-is-called-this');

    expect(await screen.findByText('No monitors match')).toBeInTheDocument();
    expect(screen.queryByText('No monitors yet')).not.toBeInTheDocument();
  });

  it('never says all is quiet for a filtered list', async () => {
    const reads = openAt('/monitors?state=up', { scenario: 'quiet' });

    await screen.findByTestId('monitor-count');

    expect(screen.queryByTestId('quiet-night')).not.toBeInTheDocument();
    expect(screen.queryByTestId('quiet-shown')).not.toBeInTheDocument();
    expect(reads).toHaveLength(1);
  });
});
