import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { createFixtureApi } from '../fixtures/fixtureApi';
import { renderDashboard } from '../test-utils';

describe('StatusPageDetailPage', () => {
  it('shows the page and links back to the list', async () => {
    renderDashboard(
      createFixtureApi({ delayMs: 0 }),
      '/status-pages/page_storefront'
    );

    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Example Store status',
      })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Status pages' })).toHaveAttribute(
      'href',
      '/status-pages'
    );
  });

  it('says when the page does not exist', async () => {
    renderDashboard(createFixtureApi({ delayMs: 0 }), '/status-pages/nope');

    expect(
      await screen.findByText('Status page not found')
    ).toBeInTheDocument();
  });

  it('shows why the read failed', async () => {
    renderDashboard(
      createFixtureApi({ scenario: 'error', delayMs: 0 }),
      '/status-pages/page_storefront'
    );

    expect(await screen.findByTestId('state-error')).toBeInTheDocument();
  });
});
