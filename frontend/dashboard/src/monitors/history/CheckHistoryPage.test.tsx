import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import { act, fireEvent, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import { fixtureError } from '../../fixtures/answers';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';
import type { CheckListOptions, ChecksApi } from '../checks/api';
import type { CheckResult, CheckResultPage } from '../checks/schemas';
import { readFilters, withFilter } from './filters';

const PATH = '/monitors/mon_checkout_api/checks';

/** Reports every observed element as in view. */
let scrollToEnd: () => void;

/**
 * Builds a check.
 *
 * @param minute - The minute it ran in, which tells it apart.
 * @param fields - What differs from a passed check.
 * @returns The check.
 */
function check(minute: number, fields: Partial<CheckResult> = {}): CheckResult {
  return {
    checked_at: `2026-12-27T08:${String(minute).padStart(2, '0')}:00Z`,
    region: 'us-west-2',
    role: 'primary',
    outcome: 'up',
    status_code: 200,
    latency_ms: 142,
    timings: { dns_ms: 4, tls_ms: null },
    error_kind: null,
    in_maintenance: false,
    ...fields,
  };
}

/**
 * The fixture source answering each check list call in turn.
 *
 * @param answers - What each call resolves or rejects with.
 * @returns The client and the options each call had.
 */
function apiListing(answers: readonly (CheckResultPage | Error)[]) {
  const calls: CheckListOptions[] = [];
  const list: ChecksApi['list'] = (_monitorId, options = {}) => {
    const answer = answers[calls.length];
    calls.push(options);
    return answer === undefined || answer instanceof Error
      ? Promise.reject(answer ?? new Error('no answer'))
      : Promise.resolve(answer);
  };
  const fixture = createFixtureApi({ delayMs: 0 });
  const api: WatchlampApi = {
    ...fixture,
    checks: { ...fixture.checks, list },
  };
  return { api, calls };
}

/**
 * Finds the history screen, apart from the frame's own lists.
 *
 * @returns Queries within the screen.
 */
async function history() {
  return within(await screen.findByTestId('page-check-history'));
}

/**
 * Reads the checks listed now.
 *
 * @returns The rows.
 */
function rowsNow(): HTMLElement[] {
  return within(screen.getByTestId('page-check-history')).queryAllByRole(
    'listitem'
  );
}

beforeEach(() => {
  const watching = new Map<IntersectionObserver, () => void>();
  scrollToEnd = () => {
    act(() => {
      [...watching.values()].forEach((notify) => {
        notify();
      });
    });
  };
  vi.stubGlobal(
    'IntersectionObserver',
    class implements IntersectionObserver {
      readonly root = null;
      readonly rootMargin = '';
      readonly scrollMargin = '';
      readonly thresholds = [];
      readonly #callback: IntersectionObserverCallback;
      constructor(callback: IntersectionObserverCallback) {
        this.#callback = callback;
      }
      observe(target: Element) {
        const rect = target.getBoundingClientRect();
        watching.set(this, () => {
          this.#callback(
            [
              {
                target,
                isIntersecting: true,
                intersectionRatio: 1,
                boundingClientRect: rect,
                intersectionRect: rect,
                rootBounds: null,
                time: 0,
              },
            ],
            this
          );
        });
      }
      unobserve() {
        watching.delete(this);
      }
      disconnect() {
        watching.delete(this);
      }
      takeRecords() {
        return [];
      }
    }
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('CheckHistoryPage', () => {
  it('reads the next page at the end and keeps the real total', async () => {
    const { api, calls } = apiListing([
      { items: [check(9), check(8)], next_cursor: 'two', total: 3 },
      { items: [check(7)], next_cursor: null },
    ]);
    renderDashboard(api, PATH);

    expect(await (await history()).findAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByTestId('check-count')).toHaveTextContent('3 checks');
    await waitForListEndTrigger();
    scrollToEnd();

    await vi.waitFor(() => {
      expect(rowsNow()).toHaveLength(3);
    });
    expect(calls.map(({ cursor }) => cursor)).toEqual([undefined, 'two']);
    expect(screen.getByTestId('check-count')).toHaveTextContent('3 checks');
    expect(screen.queryByTestId('state-loading')).not.toBeInTheDocument();
  });

  it('filters by what the URL says', async () => {
    const { api, calls } = apiListing([{ items: [], next_cursor: null }]);
    renderDashboard(api, `${PATH}?outcome=down&region=us-east-1`);

    expect(await screen.findByText('No matching checks')).toBeInTheDocument();
    expect(screen.getByText(/kept for 30 days/)).toBeInTheDocument();
    expect(calls[0]).toMatchObject({ outcome: 'down', region: 'us-east-1' });
    expect(screen.getByRole('combobox', { name: 'Outcome' })).toHaveTextContent(
      'Down'
    );
    expect(screen.getByRole('combobox', { name: 'Region' })).toHaveTextContent(
      'us-east-1'
    );
  });

  it('starts again from page one when a filter is chosen', async () => {
    const { api, calls } = apiListing([
      { items: [check(9)], next_cursor: null, total: 1 },
      { items: [check(3, { outcome: 'down' })], next_cursor: null, total: 1 },
    ]);
    renderDashboard(api, PATH);
    await (await history()).findByRole('listitem');

    fireEvent.keyDown(screen.getByRole('combobox', { name: 'Outcome' }), {
      key: 'Enter',
    });
    fireEvent.keyDown(await screen.findByRole('option', { name: 'Down' }), {
      key: 'Enter',
    });

    expect(
      await within(await (await history()).findByRole('listitem')).findByText(
        'Down'
      )
    ).toBeInTheDocument();
    expect(calls[1]).toMatchObject({ outcome: 'down', cursor: undefined });
  });

  it('does not call an empty page with more to come empty', async () => {
    const { api } = apiListing([
      { items: [], next_cursor: 'two', total: 1 },
      { items: [check(5, { outcome: 'down' })], next_cursor: null },
    ]);
    renderDashboard(api, `${PATH}?outcome=down`);

    expect(await screen.findByTestId('check-count')).toBeInTheDocument();
    expect(screen.queryByText('No matching checks')).not.toBeInTheDocument();
    await waitForListEndTrigger();
    scrollToEnd();

    expect(await (await history()).findByRole('listitem')).toHaveTextContent(
      'Down'
    );
  });

  it('says how long checks are kept when none is stored', async () => {
    const { api } = apiListing([{ items: [], next_cursor: null, total: 0 }]);
    renderDashboard(api, PATH);

    expect(await screen.findByText('No checks stored')).toBeInTheDocument();
    expect(
      screen.getByText('Checks are kept for 30 days. None ran in that time.')
    ).toBeInTheDocument();
  });

  it('opens a check to its phases', async () => {
    const { api } = apiListing([
      { items: [check(9, { role: 'confirmation' })], next_cursor: null },
    ]);
    renderDashboard(api, PATH);

    const row = await (await history()).findByRole('listitem');
    expect(row).toHaveTextContent('Confirmation of a failed check');
    expect(row).toHaveTextContent('DNS lookup4 ms');
    expect(row).toHaveTextContent('TLS handshakeNot measured');
    expect(row).toHaveTextContent('First byteNot measured');
  });

  it('keeps the checks read when a later page fails, and retries it', async () => {
    const { api, calls } = apiListing([
      { items: [check(9)], next_cursor: 'two', total: 2 },
      new Error('boom'),
      { items: [check(8)], next_cursor: null },
    ]);
    renderDashboard(api, PATH);
    await (await history()).findByRole('listitem');
    await waitForListEndTrigger();
    scrollToEnd();

    expect(await screen.findByTestId('state-error')).toBeInTheDocument();
    expect(rowsNow()).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: /retry|try again/i }));

    await vi.waitFor(() => {
      expect(rowsNow()).toHaveLength(2);
    });
    expect(calls[2]?.cursor).toBe('two');
  });

  it('starts again when the API no longer accepts the cursor', async () => {
    const { api, calls } = apiListing([
      { items: [check(9)], next_cursor: 'old', total: 1 },
      fixtureError({
        status: 400,
        code: 'INVALID_CURSOR',
        message: 'Invalid cursor.',
        path: PATH,
      }),
      { items: [check(4), check(3)], next_cursor: null, total: 2 },
    ]);
    renderDashboard(api, PATH);
    await (await history()).findByRole('listitem');
    await waitForListEndTrigger();
    scrollToEnd();

    await vi.waitFor(() => {
      expect(rowsNow()).toHaveLength(2);
    });
    expect(calls[2]?.cursor).toBeUndefined();
    expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
  });

  it('says when the monitor does not exist', async () => {
    renderDashboard(
      createFixtureApi({ delayMs: 0 }),
      '/monitors/mon_does_not_exist/checks'
    );

    expect(await screen.findByText('Monitor not found')).toBeInTheDocument();
  });
});

describe('the filters in the URL', () => {
  it('ignores values that are not on offer', () => {
    expect(
      readFilters(new URLSearchParams('outcome=paused&region=mars-1'))
    ).toEqual({});
  });

  it('drops a cleared filter and keeps the rest', () => {
    const params = new URLSearchParams('outcome=down&fixture=error');

    expect(withFilter(params, 'outcome', 'any').toString()).toBe(
      'fixture=error'
    );
    expect(withFilter(params, 'region', 'us-east-1').toString()).toBe(
      'outcome=down&fixture=error&region=us-east-1'
    );
  });
});
