import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

/**
 * Finds a channel's row on the alerts page.
 *
 * @param page - The page.
 * @param name - The channel's name.
 * @returns The row.
 */
function channelRow(page: Page, name: string) {
  return page
    .getByTestId('page-alerts')
    .getByRole('listitem')
    .filter({ hasText: name });
}

test('turns channels on and off and deletes one', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/alerts');

  const stopped = channelRow(page, 'Incident webhook');
  await expect(stopped).toContainText('refused the delivery with 410');
  await stopped.getByRole('switch').click();
  await expect(stopped).not.toContainText('turned this channel off');
  await expect(stopped.getByRole('switch')).toBeChecked();

  await page.getByRole('button', { name: 'Delete Platform team' }).click();
  await page.getByRole('button', { name: 'Delete channel' }).click();
  await expect(channelRow(page, 'Platform team')).toHaveCount(0);
  await expect(page.getByTestId('channel-count')).toHaveText('3 channels');
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`draws the channels in the ${colorScheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.goto('/alerts');

    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      colorScheme
    );
    await expect(channelRow(page, 'On-call email')).toBeVisible();
  });
}

for (const width of [390, 1152]) {
  test(`fits a ${String(width)} pixel wide window`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/alerts');
    await expect(channelRow(page, 'Incident webhook')).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}
