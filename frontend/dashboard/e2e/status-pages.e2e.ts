import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('opens a status page from the list', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/status-pages');

  await expect(page.getByTestId('status-page-count')).toHaveText(
    '3 status pages'
  );
  await page.getByRole('link', { name: 'Example Store status' }).click();

  await expect(page).toHaveURL(/\/status-pages\/page_storefront$/);
  await expect(
    page.getByRole('heading', { name: 'Example Store status', level: 1 })
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test('shows the empty state', async ({ page }) => {
  await page.goto('/status-pages?fixture=empty');

  await expect(page.getByText('No status pages yet')).toBeVisible();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('fits the list without sideways scrolling', async ({ page }) => {
    await page.goto('/status-pages');
    await expect(
      page.getByRole('link', { name: 'Example Store status' })
    ).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
