import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('lists open and resolved incidents and scrolls past one page', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/incidents');

  await expect(
    page.getByRole('list', { name: 'Open incidents' }).getByRole('listitem')
  ).toHaveCount(3);
  await page.getByRole('tab', { name: 'Resolved 40' }).click();
  await expect(page).toHaveURL(/state=resolved/);

  const rows = page
    .getByRole('list', { name: 'Resolved incidents' })
    .getByRole('listitem');
  await expect(rows).toHaveCount(25);
  await rows.last().scrollIntoViewIfNeeded();
  await expect(rows).toHaveCount(40);
  await expect(page.getByRole('tab', { name: 'Resolved 40' })).toBeVisible();
  expect(errors).toEqual([]);
});

test('says when there are no incidents', async ({ page }) => {
  await page.goto('/incidents?fixture=empty');

  await expect(page.getByText('No open incidents')).toBeVisible();
  await page.getByRole('tab', { name: 'Resolved 0' }).click();
  await expect(page.getByText('No incidents yet')).toBeVisible();
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`the incident list fits a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/incidents');
    await expect(
      page.getByRole('link', { name: 'Payments webhook receiver is down' })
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
