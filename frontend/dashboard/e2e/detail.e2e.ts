import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('opens a monitor from the list and shows its configuration', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/monitors');

  await page.getByRole('link', { name: 'Checkout API' }).click();

  await expect(page).toHaveURL(/\/monitors\/mon_checkout_api$/);
  await expect(
    page.getByRole('heading', { name: 'Checkout API', level: 1 })
  ).toBeVisible();
  await expect(page.getByText('200–299, 304')).toBeVisible();
  await expect(page.getByText('History is not available yet')).toBeVisible();
  expect(errors).toEqual([]);
});

test('says when a monitor does not exist', async ({ page }) => {
  await page.goto('/monitors/mon_does_not_exist');

  await expect(page.getByText('Monitor not found')).toBeVisible();
  await page.getByRole('link', { name: 'All monitors' }).click();
  await expect(page).toHaveURL(/\/monitors$/);
});

test('shows the error state', async ({ page }) => {
  await page.goto('/monitors/mon_checkout_api?fixture=error');

  await expect(page.getByTestId('state-error')).toBeVisible();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('fits the detail page without sideways scrolling', async ({ page }) => {
    await page.goto('/monitors/mon_checkout_api');
    await expect(
      page.getByRole('heading', { name: 'Checkout API', level: 1 })
    ).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
