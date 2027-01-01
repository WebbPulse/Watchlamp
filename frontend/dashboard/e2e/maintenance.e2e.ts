import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

test.use({ timezoneId: 'America/New_York' });

/**
 * Schedules a window from the maintenance page.
 *
 * @param page - The page.
 */
async function scheduleWindow(page: Page): Promise<void> {
  await page.goto('/maintenance');
  await page.getByRole('link', { name: 'Schedule maintenance' }).click();
  await page.getByLabel(/^Title/).fill('Cache swap');
  await page.getByLabel(/^Starts/).fill('2027-01-05T17:30');
  await page.getByLabel(/^Ends/).fill('2027-01-05T18:30');
  await page.getByRole('checkbox', { name: /Checkout API/ }).click();
  await page.getByRole('button', { name: 'Schedule', exact: true }).click();
  await expect(page.getByText('Maintenance scheduled.')).toBeVisible();
}

test('schedules, edits and cancels a window', async ({ page }) => {
  const errors = collectPageErrors(page);
  await scheduleWindow(page);
  await expect(page).toHaveURL(/\/maintenance\/[^/]+\/edit$/);
  await expect(page.getByLabel(/^Starts/)).toHaveValue('2027-01-05T17:30');
  await expect(page.getByText('America/New_York')).toBeVisible();

  await page.getByLabel(/^Ends/).fill('2027-01-05T17:00');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(
    page.getByText('The end must be after the start.')
  ).toBeVisible();
  await page.getByLabel(/^Ends/).fill('2027-01-05T19:00');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('Changes saved.')).toBeVisible();

  await page.getByRole('button', { name: 'Cancel maintenance' }).click();
  await page.getByRole('button', { name: 'Keep it' }).click();
  await expect(page.getByLabel(/^Ends/)).toHaveValue('2027-01-05T19:00');
  await page.getByRole('button', { name: 'Cancel maintenance' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Cancel maintenance' })
    .click();

  await expect(page).toHaveURL(/\/maintenance$/);
  await expect(page.getByText('Maintenance window cancelled.')).toBeVisible();
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await scheduleWindow(page);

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

test('ends the page just after the form on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/maintenance/new');
  await expect(
    page.getByRole('checkbox', { name: /Checkout API/ })
  ).toBeVisible();

  const blank = await page.locator('.wl-maintenance-form').evaluate((form) => {
    const formEnd = form.getBoundingClientRect().bottom + window.scrollY;
    return document.documentElement.scrollHeight - formEnd;
  });
  expect(blank).toBeLessThan(200);
});
