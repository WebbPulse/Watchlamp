import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it, vi } from 'vitest';

import type { WatchlampApi } from '../../api/client';
import type { CustomDomainStatus } from '../../api/schemas';
import { createFixtureApi } from '../../fixtures/fixtureApi';
import { renderDashboard } from '../../test-utils';

const DOMAIN = 'status.example.com';

const TARGET = {
  name: DOMAIN,
  type: 'CNAME',
  value: 'page_developers.status.example.net',
};

const VALIDATION = {
  name: `_abc.${DOMAIN}`,
  type: 'CNAME',
  value: '_def.validations.example.net',
};

/**
 * A client over the fixture source with some status page calls replaced.
 *
 * @param calls - The replacements.
 * @returns The client.
 */
function apiWith(calls: Partial<WatchlampApi['statusPages']>): WatchlampApi {
  const base = createFixtureApi({ delayMs: 0 });
  return { ...base, statusPages: { ...base.statusPages, ...calls } };
}

/**
 * Opens a page whose domain is in one state.
 *
 * @param status - The state the API answers with.
 * @returns The custom domain card.
 */
async function openWithStatus(
  status: CustomDomainStatus | null
): Promise<HTMLElement> {
  const base = createFixtureApi({ delayMs: 0 });
  renderDashboard(
    apiWith({
      get: async (pageId) => ({
        ...(await base.statusPages.get(pageId)),
        custom_domain_status: status,
      }),
    }),
    '/status-pages/page_developers'
  );
  return screen.findByTestId('custom-domain');
}

/**
 * An API refusal.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @param message - The API's message.
 * @returns The error.
 */
function refusal(status: number, code: string, message: string): ApiError {
  return new ApiError({
    status,
    statusText: 'Refused',
    method: 'PATCH',
    url: '/v1/status-pages/page_storefront',
    body: {
      success: false,
      status,
      error_code: code,
      message,
      request_id: 'test',
    },
  });
}

/**
 * Types a domain and submits it.
 *
 * @param domain - The domain.
 */
async function setDomain(domain: string): Promise<void> {
  fireEvent.change(await screen.findByRole('textbox', { name: 'Domain' }), {
    target: { value: domain },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Set domain' }));
}

describe('a custom domain that is set', () => {
  it.each([
    ['pending_dns', 'cname_missing', 'Waiting for DNS', 'was not found'],
    ['pending_dns', 'cname_mismatch', 'Waiting for DNS', 'somewhere else'],
    [
      'pending_dns',
      'validation_record_missing',
      'Waiting for DNS',
      'Add the certificate record',
    ],
    ['pending_dns', 'new_reason', 'Waiting for DNS', 'Add the records below'],
    [
      'validating',
      'certificate_not_requested',
      'Setting up',
      'still has to request a certificate',
    ],
    [
      'validating',
      'certificate_not_attached',
      'Setting up',
      'put the certificate into use',
    ],
    ['validating', 'route_pending', 'Setting up', 'connecting the domain'],
    ['active', null, 'Live', 'Visitors can open'],
    ['failed', 'CAA_ERROR', 'Failed', 'Reason: CAA_ERROR.'],
  ] as const)('explains %s (%s)', async (state, reason, label, detail) => {
    const card = await openWithStatus({
      state,
      reason,
      target: TARGET,
      validation_record: null,
    });

    expect(within(card).getByTestId('domain-state')).toHaveTextContent(label);
    expect(card).toHaveTextContent(detail);
  });

  it('says it could not check when the API has no state', async () => {
    const card = await openWithStatus(null);

    expect(within(card).getByTestId('domain-state')).toHaveTextContent(
      'Could not check'
    );
    expect(
      within(card).queryByRole('region', { name: 'Page record' })
    ).not.toBeInTheDocument();
  });

  it('links to the domain only once it is live', async () => {
    const card = await openWithStatus({
      state: 'active',
      reason: null,
      target: TARGET,
      validation_record: VALIDATION,
    });

    expect(within(card).getByRole('link', { name: DOMAIN })).toHaveAttribute(
      'href',
      `https://${DOMAIN}`
    );
  });

  it('warns about root and proxied domains while the record is missing', async () => {
    const card = await openWithStatus({
      state: 'pending_dns',
      reason: 'cname_missing',
      target: TARGET,
      validation_record: null,
    });

    expect(card).toHaveTextContent('turn the proxy off');
    expect(within(card).queryByRole('link')).not.toBeInTheDocument();
  });

  it('copies each part of both records', async () => {
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const card = await openWithStatus({
      state: 'pending_dns',
      reason: 'validation_record_missing',
      target: TARGET,
      validation_record: VALIDATION,
    });

    for (const button of within(card).getAllByRole('button', {
      name: /^Copy/,
    })) {
      fireEvent.click(button);
    }

    await waitFor(() => {
      expect(writeText.mock.calls).toEqual([
        [TARGET.name],
        [TARGET.value],
        [VALIDATION.name],
        [VALIDATION.value],
      ]);
    });
    vi.unstubAllGlobals();
  });

  it('checks again on demand', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    let isLive = false;
    renderDashboard(
      apiWith({
        get: async (pageId) => ({
          ...(await base.statusPages.get(pageId)),
          custom_domain_status: {
            state: isLive ? 'active' : 'pending_dns',
            reason: isLive ? null : 'cname_missing',
            target: TARGET,
            validation_record: null,
          },
        }),
      }),
      '/status-pages/page_developers'
    );
    expect(await screen.findByTestId('domain-state')).toHaveTextContent(
      'Waiting for DNS'
    );

    isLive = true;
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));

    await waitFor(() => {
      expect(screen.getByTestId('domain-state')).toHaveTextContent('Live');
    });
  });

  it('says when a check did not go through', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    let isDown = false;
    renderDashboard(
      apiWith({
        get: (pageId) =>
          isDown
            ? Promise.reject(refusal(400, 'BAD', 'No.'))
            : base.statusPages.get(pageId),
      }),
      '/status-pages/page_developers'
    );
    await screen.findByTestId('domain-state');

    isDown = true;
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'may be out of date'
    );
  });

  it('is removed only after confirming', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    renderDashboard(base, '/status-pages/page_developers');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Remove domain' })
    );
    const dialog = await screen.findByRole('dialog');
    expect((await base.statusPages.get('page_developers')).custom_domain).toBe(
      DOMAIN
    );
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Remove domain' })
    );

    expect(
      await screen.findByRole('textbox', { name: 'Domain' })
    ).toBeInTheDocument();
    const stored = await base.statusPages.get('page_developers');
    expect(stored.custom_domain).toBeNull();
    expect(stored.components).toHaveLength(1);
  });

  it('stays when removing it fails', async () => {
    renderDashboard(
      apiWith({
        update: () => Promise.reject(refusal(400, 'BAD', 'Not today.')),
      }),
      '/status-pages/page_developers'
    );

    fireEvent.click(
      await screen.findByRole('button', { name: 'Remove domain' })
    );
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Remove domain' })
    );

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Not today.'
    );
  });
});

describe('setting a custom domain', () => {
  it('shows the record to publish and moves focus to the card', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    const update = vi.fn<WatchlampApi['statusPages']['update']>(
      (pageId, change) => base.statusPages.update(pageId, change)
    );
    renderDashboard(
      { ...base, statusPages: { ...base.statusPages, update } },
      '/status-pages/page_storefront'
    );

    await setDomain(' Status.Example.org ');

    const record = await screen.findByRole('region', { name: 'Page record' });
    expect(update).toHaveBeenCalledWith('page_storefront', {
      version: 1,
      custom_domain: 'status.example.org',
    });
    expect(record).toHaveTextContent('page_storefront.status.example.net');
    expect(
      screen.getByRole('heading', { name: 'Custom domain' })
    ).toHaveFocus();
  });

  it('refuses something that is not a domain without asking the API', async () => {
    const update = vi.fn(() => Promise.reject(new Error('not used')));
    renderDashboard(apiWith({ update }), '/status-pages/page_storefront');

    await setDomain('https://status.example.org');

    expect(screen.getByRole('alert')).toHaveTextContent('without https://');
    expect(update).not.toHaveBeenCalled();
  });

  it.each([
    [
      403,
      'PLAN_LIMIT_EXCEEDED',
      'Custom domains are not included in the free plan.',
    ],
    [409, 'DOMAIN_TAKEN', 'That custom domain is already in use.'],
    [
      422,
      'RESERVED_DOMAIN',
      'A custom domain cannot sit under the shared status domain.',
    ],
  ])('shows a %i %s in the API’s own words', async (status, code, message) => {
    renderDashboard(
      apiWith({
        update: () => Promise.reject(refusal(status, code, message)),
      }),
      '/status-pages/page_storefront'
    );

    await setDomain('status.example.org');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(message);
    expect(within(alert).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Domain' })).toHaveValue(
      'status.example.org'
    );
  });

  it('can be tried again after the page changed', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    renderDashboard(base, '/status-pages/page_storefront');
    await screen.findByRole('textbox', { name: 'Domain' });
    await base.statusPages.update('page_storefront', {
      version: 1,
      components: [],
    });

    await setDomain('status.example.org');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'the domain was not set'
    );
    await screen.findByText('This page shows no components yet.');
    fireEvent.click(screen.getByRole('button', { name: 'Set domain' }));

    expect(
      await screen.findByRole('region', { name: 'Page record' })
    ).toBeInTheDocument();
  });

  it('says it could not check when the read after setting fails', async () => {
    const base = createFixtureApi({ delayMs: 0 });
    let isDown = false;
    renderDashboard(
      apiWith({
        get: (pageId) =>
          isDown
            ? Promise.reject(refusal(400, 'BAD', 'No.'))
            : base.statusPages.get(pageId),
        update: (pageId, change) => {
          isDown = true;
          return base.statusPages.update(pageId, change);
        },
      }),
      '/status-pages/page_storefront'
    );

    await setDomain('status.example.org');

    expect(await screen.findByTestId('domain-state')).toHaveTextContent(
      'Could not check'
    );
  });
});
