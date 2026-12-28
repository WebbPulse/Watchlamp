import { fireEvent, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import type { WatchlampApi } from '../api/client';
import type { StatusPageList } from '../api/schemas';
import { createFixtureApi } from '../fixtures/fixtureApi';
import { fixtureStatusPages } from '../fixtures/fixtureStatusPages';
import { renderDashboard, unreadStatusPages } from '../test-utils';
import { describePageCount } from './display';

const [storefront, developers, internal] = fixtureStatusPages();

/**
 * A client whose status page list answers with the given results in turn.
 *
 * @param answers - The pages or errors to answer with, in order.
 * @returns The client and the cursors it was asked for.
 */
function apiAnswering(answers: readonly (StatusPageList | Error)[]) {
  const cursors: (string | undefined)[] = [];
  const api: WatchlampApi = {
    ...createFixtureApi({ delayMs: 0 }),
    statusPages: {
      ...unreadStatusPages(),
      list: (options) => {
        cursors.push(options?.cursor);
        const answer = answers[cursors.length - 1];
        return answer === undefined || answer instanceof Error
          ? Promise.reject(answer ?? new Error('no more pages'))
          : Promise.resolve(answer);
      },
    },
  };
  return { api, cursors };
}

describe('StatusPageListPage', () => {
  it('lists each page with its address and component count', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/status-pages');

    const link = await screen.findByRole('link', {
      name: 'Example Store status',
    });
    expect(link).toHaveAttribute('href', '/status-pages/page_storefront');
    const [first, second, third] = within(
      screen.getByRole('list', { name: 'Status pages' })
    ).getAllByRole('listitem');
    expect(first).toHaveTextContent('example-store');
    expect(first).toHaveTextContent('4 components');
    expect(second).toHaveTextContent('status.example.com');
    expect(second).toHaveTextContent('1 component');
    expect(third).toHaveTextContent('No components');
    expect(screen.getByTestId('status-page-count')).toHaveTextContent(
      '3 status pages'
    );
  });

  it('reads later pages on request and keeps the first total', async () => {
    const { api, cursors } = apiAnswering([
      { items: [storefront!, developers!], next_cursor: 'c2', total: 3 },
      { items: [internal!], next_cursor: null, total: null },
    ]);
    renderDashboard(api, '/status-pages');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Load more status pages' })
    );

    await screen.findByRole('link', { name: 'Internal tools' });
    expect(cursors).toEqual([undefined, 'c2']);
    expect(screen.getByTestId('status-page-count')).toHaveTextContent(
      '3 status pages'
    );
    expect(
      screen.queryByRole('button', { name: 'Load more status pages' })
    ).not.toBeInTheDocument();
  });

  it('starts again when the API rejects a cursor', async () => {
    const { api, cursors } = apiAnswering([
      { items: [storefront!], next_cursor: 'old', total: 2 },
      new ApiError({
        status: 400,
        statusText: 'Bad Request',
        method: 'GET',
        url: '/v1/status-pages',
        body: {
          success: false,
          status: 400,
          error_code: 'INVALID_CURSOR',
          message: 'The cursor is not valid.',
          request_id: 'test',
        },
      }),
      { items: [developers!], next_cursor: null, total: 1 },
    ]);
    renderDashboard(api, '/status-pages');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Load more status pages' })
    );

    await screen.findByRole('link', { name: 'Developer platform' });
    expect(cursors).toEqual([undefined, 'old', undefined]);
    expect(screen.queryByTestId('state-error')).not.toBeInTheDocument();
  });

  it('says when there are none', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'empty', delayMs: 0 }),
      '/status-pages'
    );

    expect(await screen.findByText('No status pages yet')).toBeInTheDocument();
  });

  it('shows why the list failed', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'error', delayMs: 0 }),
      '/status-pages'
    );

    expect(await screen.findByTestId('state-error')).toHaveTextContent(
      'Status pages are unavailable right now.'
    );
  });
});

describe('describePageCount', () => {
  it('never calls the loaded rows a total', () => {
    expect(describePageCount(2, true, null)).toBe('2 shown, more to load');
    expect(describePageCount(2, false, null)).toBe('2 shown');
  });

  it('uses the singular for exactly one', () => {
    expect(describePageCount(1, false, { total: 1, isLowerBound: false })).toBe(
      '1 status page'
    );
  });
});
