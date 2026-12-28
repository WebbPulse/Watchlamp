import { act, fireEvent, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../api/client';
import { createFixtureApi } from '../fixtures/fixtureApi';
import { fixtureIncidents } from '../fixtures/fixtureIncidents';
import { renderDashboard } from '../test-utils';
import type { IncidentListOptions } from './api';
import type { IncidentPage } from './schemas';

/** The callbacks of the observers watching a list's end. */
const observers = new Set<IntersectionObserverCallback>();

/** An IntersectionObserver that reports only when a test says so. */
class ManualObserver implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin = '';
  readonly scrollMargin = '';
  readonly thresholds = [];

  /**
   * Remembers the callback.
   *
   * @param callback - What to call when the end comes into view.
   */
  constructor(private readonly callback: IntersectionObserverCallback) {}

  /** Starts watching. */
  observe(): void {
    observers.add(this.callback);
  }

  /** Stops watching one element. */
  unobserve(): void {
    observers.delete(this.callback);
  }

  /** Stops watching. */
  disconnect(): void {
    observers.delete(this.callback);
  }

  /**
   * Reports nothing pending.
   *
   * @returns No entries.
   */
  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }
}

beforeEach(() => {
  observers.clear();
  vi.stubGlobal('IntersectionObserver', ManualObserver);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** Scrolls the list's end into view. */
async function reachListEnd(): Promise<void> {
  await waitForListEndTrigger();
  const target = document.createElement('div');
  const rect = target.getBoundingClientRect();
  act(() => {
    for (const callback of observers) {
      callback(
        [
          {
            isIntersecting: true,
            intersectionRatio: 1,
            time: 0,
            target,
            boundingClientRect: rect,
            intersectionRect: rect,
            rootBounds: null,
          },
        ],
        new ManualObserver(callback)
      );
    }
  });
}

/**
 * A client whose open list answers in turn and whose resolved list is empty.
 *
 * @param answers - The open list's pages or failures, in order.
 * @returns The client and the calls the open list got.
 */
function apiAnswering(answers: readonly (IncidentPage | Error)[]) {
  const cursors: (string | undefined)[] = [];
  const fixture = createFixtureApi({ delayMs: 0 });
  const api: WatchlampApi = {
    ...fixture,
    incidents: {
      ...fixture.incidents,
      list: ({ state, cursor }: IncidentListOptions) => {
        if (state === 'resolved') {
          return Promise.resolve(pageOf([], null, 0));
        }
        cursors.push(cursor);
        const answer =
          answers[cursors.length - 1] ?? new Error('no more answers');
        return answer instanceof Error
          ? Promise.reject(answer)
          : Promise.resolve(answer);
      },
    },
  };
  return { api, cursors };
}

/**
 * Builds one page.
 *
 * @param items - The incidents.
 * @param nextCursor - The next page's cursor.
 * @param total - The list's total.
 * @returns The page.
 */
function pageOf(
  items: IncidentPage['items'],
  nextCursor: string | null,
  total: number | null
): IncidentPage {
  return {
    items,
    next_cursor: nextCursor,
    total,
    total_is_lower_bound: false,
  };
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
    method: 'GET',
    url: '/v1/incidents',
    body: { success: false, message: `Refused: ${code}.`, error_code: code },
  });
}

const [first, second, third] = fixtureIncidents();

describe('the incidents screen', () => {
  it('shows the open incidents and counts both tabs', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/incidents');

    const list = await screen.findByRole('list', { name: 'Open incidents' });
    expect(
      within(list)
        .getAllByRole('link')
        .map((link) => link.textContent)
    ).toEqual([
      'Payments webhook receiver is down',
      'Search is answering slowly',
      'Some customers cannot sign in',
    ]);
    expect(await screen.findByRole('tab', { name: 'Open 3' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    expect(
      await screen.findByRole('tab', { name: 'Resolved 40' })
    ).toBeVisible();
  });

  it('says what each incident is, where it came from and what it affects', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/incidents');

    const link = await screen.findByRole('link', {
      name: 'Some customers cannot sign in',
    });
    expect(link).toHaveAttribute('href', '/incidents/inc_sign_in_errors');
    await screen.findByText('Affects Auth service, Checkout API');
    const row = within(link.closest('li')!);
    expect(row.getByText('Error')).toBeVisible();
    expect(row.getByText('Monitoring')).toBeVisible();
    expect(row.getByText('Declared manually')).toBeVisible();
    expect(row.getByText(/^Started/)).toBeVisible();
    expect(row.queryByText(/^Resolved/)).not.toBeInTheDocument();
    expect(screen.getByText('Detected by Search')).toBeVisible();
  });

  it('switches to the resolved incidents and reads on at the list end', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/incidents');

    fireEvent.mouseDown(
      await screen.findByRole('tab', { name: 'Resolved 40' }),
      { button: 0 }
    );

    const list = await screen.findByRole('list', {
      name: 'Resolved incidents',
    });
    expect(within(list).getAllByRole('listitem')).toHaveLength(25);
    const [newest] = within(list).getAllByRole('listitem');
    expect(within(newest!).getAllByText('Resolved')).toHaveLength(2);

    await reachListEnd();

    await within(list).findByRole('link', { name: /\(#1\)$/ });
    expect(within(list).getAllByRole('listitem')).toHaveLength(40);
    expect(screen.getByRole('tab', { name: 'Resolved 40' })).toBeVisible();
  });

  it('opens on the tab the URL names', async () => {
    renderDashboard(
      createFixtureApi({ delayMs: 0 }),
      '/incidents?state=resolved'
    );

    expect(
      await screen.findByRole('list', { name: 'Resolved incidents' })
    ).toBeVisible();
  });

  it('still counts a list reopened from its cached rows', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const opened = renderDashboard(api, '/incidents');
    await screen.findByRole('tab', { name: 'Resolved 40' });
    opened.unmount();

    renderDashboard(api, '/incidents');

    expect(screen.getByRole('tab', { name: 'Resolved 40' })).toBeVisible();
  });

  it('keeps the rows when the next page fails and reads it on retry', async () => {
    const { api, cursors } = apiAnswering([
      pageOf([first!, second!], 'c2', 3),
      refusal(503, 'SERVICE_UNAVAILABLE'),
      pageOf([third!], null, null),
    ]);
    renderDashboard(api, '/incidents');
    await screen.findByRole('link', { name: first!.title });

    await reachListEnd();
    const alert = await screen.findByTestId('state-error');
    expect(screen.getByRole('link', { name: first!.title })).toBeVisible();
    fireEvent.click(within(alert).getByRole('button'));

    await screen.findByRole('link', { name: third!.title });
    expect(cursors).toEqual([undefined, 'c2', 'c2']);
    expect(screen.getByRole('tab', { name: 'Open 3' })).toBeVisible();
  });

  it('starts again when the API rejects a cursor', async () => {
    const { api, cursors } = apiAnswering([
      pageOf([first!], 'old', 2),
      refusal(400, 'INVALID_CURSOR'),
      pageOf([second!], null, 1),
    ]);
    renderDashboard(api, '/incidents');
    await screen.findByRole('link', { name: first!.title });

    await reachListEnd();

    await screen.findByRole('link', { name: second!.title });
    expect(cursors).toEqual([undefined, 'old', undefined]);
    expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
  });

  it('says when nothing is open and when nothing was ever resolved', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'empty', delayMs: 0 }),
      '/incidents'
    );

    expect(await screen.findByText('No open incidents')).toBeVisible();
    fireEvent.mouseDown(
      await screen.findByRole('tab', { name: 'Resolved 0' }),
      { button: 0 }
    );
    expect(await screen.findByText('No incidents yet')).toBeVisible();
  });

  it('shows why the list failed', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'error', delayMs: 0 }),
      '/incidents'
    );

    expect(await screen.findByTestId('state-error')).toHaveTextContent(
      'Incidents are unavailable right now.'
    );
    expect(screen.getByRole('tab', { name: 'Open' })).toBeVisible();
  });
});
