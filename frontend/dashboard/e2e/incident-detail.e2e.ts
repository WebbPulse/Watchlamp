import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('posts an update on an incident, then resolves it', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/incidents');
  await page
    .getByRole('link', { name: 'Payments webhook receiver is down' })
    .click();

  const updates = page
    .getByRole('list', { name: 'Updates' })
    .getByRole('listitem');
  await expect(updates).toHaveCount(1);

  await page.getByRole('combobox', { name: 'Status' }).click();
  await page.getByRole('option', { name: 'Identified' }).click();
  await page
    .getByRole('textbox', { name: /^Update/ })
    .fill('The delivery queue is stuck.');
  await page.getByRole('button', { name: 'Post update' }).click();
  await expect(page.getByText('Update posted.')).toBeVisible();
  await expect(updates).toHaveCount(2);
  await expect(updates.first()).toContainText('The delivery queue is stuck.');

  await page.getByRole('button', { name: 'Resolve', exact: true }).click();
  await page
    .getByRole('textbox', { name: /^Update/ })
    .fill('Webhooks are flowing again.');
  await page.getByRole('button', { name: 'Post and resolve' }).click();
  await expect(page.getByText('Incident resolved.')).toBeVisible();
  await expect(updates).toHaveCount(3);

  await page.getByRole('link', { name: 'Incidents' }).last().click();
  await expect(page.getByRole('tab', { name: 'Open 2' })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Resolved 41' })).toBeVisible();
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`an incident fits a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/incidents/inc_sign_in_errors');
    await expect(page.getByText('Declared manually')).toBeVisible();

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
