import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test.use({ timezoneId: 'America/New_York' });

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime('2026-12-27T12:00:00Z');
});

test('groups windows by phase and opens one', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/maintenance');

  await expect(page.getByTestId('maintenance-count')).toHaveText(
    '3 maintenance windows'
  );
  await expect(page.getByRole('heading', { level: 2 })).toHaveText([
    'In progress',
    'Upcoming',
    'Past',
  ]);
  const upcoming = page.getByRole('region', { name: 'Upcoming' });
  await expect(upcoming).toContainText(/Feb 2, 2027, 5:00/);
  await expect(upcoming).toContainText('Checkout API');
  await expect(page.getByText('Times are in America/New_York.')).toBeVisible();

  await upcoming.getByRole('link', { name: 'Database upgrade' }).click();
  await expect(page).toHaveURL(/\/maintenance\/mnt_database_upgrade\/edit$/);
  expect(errors).toEqual([]);
});

test('drops a window once it is cancelled', async ({ page }) => {
  await page.goto('/maintenance');
  await page.getByRole('link', { name: 'Database upgrade' }).click();
  await page.getByRole('button', { name: 'Cancel maintenance' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Cancel maintenance' })
    .click();

  await expect(page.getByTestId('maintenance-count')).toHaveText(
    '2 maintenance windows'
  );
  await expect(page.getByText('Database upgrade')).toHaveCount(0);
});

test('shows the empty state', async ({ page }) => {
  await page.goto('/maintenance?fixture=empty');

  await expect(page.getByText('No maintenance yet')).toBeVisible();
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits the list on a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/maintenance');
    await expect(
      page.getByRole('link', { name: 'Database upgrade' })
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
