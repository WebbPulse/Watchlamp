import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('sets a domain, shows its record and removes it', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/status-pages/page_storefront');
  const card = page.getByTestId('custom-domain');

  await card.getByLabel('Domain', { exact: true }).fill('status.example.org');
  await card.getByRole('button', { name: 'Set domain' }).click();

  await expect(card.getByTestId('domain-state')).toHaveText('Waiting for DNS');
  await expect(card.getByRole('region', { name: 'Page record' })).toContainText(
    'page_storefront.status.example.net'
  );

  await card.getByRole('button', { name: 'Remove domain' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Remove domain' })
    .click();
  await expect(card.getByRole('button', { name: 'Set domain' })).toBeVisible();
  expect(errors).toEqual([]);
});

test('copies a record value', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/status-pages/page_developers');

  await page.getByRole('button', { name: /certificate record value/ }).click();

  await expect
    .poll(() => page.evaluate(() => navigator.clipboard.readText()))
    .toBe('_a94d1c7e20b84f35a6d2.validations.example.net');
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits a phone in the ${colorScheme} theme`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/status-pages/page_developers');
    await expect(
      page.getByRole('region', { name: 'Certificate record' })
    ).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      colorScheme
    );

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}
