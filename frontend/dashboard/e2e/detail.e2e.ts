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
  await expect(page.getByRole('figure')).toHaveCount(2);
  await expect(
    page.getByRole('region', { name: 'Recent checks' }).getByRole('listitem')
  ).toHaveCount(20);
  expect(errors).toEqual([]);
});

test('reads the uptime chart day by day from the keyboard', async ({
  page,
}) => {
  await page.goto('/monitors/mon_checkout_api');
  const chart = page.getByRole('slider', { name: 'Uptime by day' });

  await chart.focus();
  await expect(page.getByTestId('day-readout')).toContainText('so far');
  await chart.press('Home');

  await expect(page.getByTestId('day-readout')).toContainText('No checks ran');
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`draws the charts in the ${colorScheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.goto('/monitors/mon_checkout_api');

    await expect(
      page.getByRole('figure', { name: 'Response time by day' })
    ).toBeVisible();
    await expect(
      page.getByRole('figure', { name: 'Uptime by day' })
    ).toBeVisible();
  });
}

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
    await expect(page.getByRole('figure')).toHaveCount(2);

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
