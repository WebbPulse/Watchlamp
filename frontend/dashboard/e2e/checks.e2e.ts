import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

const PATH = '/monitors/mon_checkout_api/checks';

test('lists every check from the detail page, past one page', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/monitors/mon_checkout_api');
  await page.getByRole('link', { name: 'All checks' }).click();

  await expect(page).toHaveURL(/\/monitors\/mon_checkout_api\/checks$/);
  await expect(page.getByTestId('check-count')).toHaveText('134 checks');
  const rows = page.getByTestId('page-check-history').getByRole('listitem');
  await expect(async () => {
    await page.mouse.wheel(0, 4000);
    await expect(rows).toHaveCount(134, { timeout: 500 });
  }).toPass();
  expect(errors).toEqual([]);
});

test('keeps the filters in the URL across a reload', async ({ page }) => {
  await page.goto(PATH);
  await page.getByRole('combobox', { name: 'Outcome' }).click();
  await page.getByRole('option', { name: 'Down' }).click();
  await page.getByRole('combobox', { name: 'Region' }).click();
  await page.getByRole('option', { name: 'us-east-1' }).click();

  await expect(page).toHaveURL(/outcome=down&region=us-east-1$/);
  const rows = page.getByTestId('page-check-history').getByRole('listitem');
  await expect(rows).toHaveCount(4);
  await page.reload();
  await expect(rows).toHaveCount(4);

  await rows.first().locator('summary').click();
  await expect(rows.first()).toContainText('Confirmation of a failed check');
  await expect(rows.first().getByText('DNS lookup')).toBeVisible();
});

test('says how long checks are kept when none is stored', async ({ page }) => {
  await page.goto('/monitors/mon_new_region/checks');

  await expect(page.getByText(/kept for 30 days/)).toBeVisible();
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits a phone in the ${colorScheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(PATH);
    await expect(page.getByTestId('check-count')).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}
