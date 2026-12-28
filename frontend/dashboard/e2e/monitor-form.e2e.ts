import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

/**
 * Creates a monitor from the list page.
 *
 * @param page - The page.
 */
async function createMonitor(page: Page): Promise<void> {
  await page.goto('/monitors?fixture=quiet');
  await page.getByRole('link', { name: 'New monitor' }).click();
  await page.getByLabel(/^Name/).fill('Aardvark API');
  await page.getByLabel(/^URL/).fill('https://aardvark.example.com/health');
  await page.getByRole('combobox', { name: 'Check', exact: true }).click();
  await page.getByRole('option', { name: 'Every minute' }).click();
  await page.getByRole('button', { name: 'Create monitor' }).click();
  await expect(
    page.getByRole('heading', { name: 'Aardvark API' })
  ).toBeVisible();
}

/**
 * Picks an item from a listed monitor's menu.
 *
 * @param page - The page, showing the list.
 * @param name - The monitor's name.
 * @param item - The item.
 */
async function choose(page: Page, name: string, item: string): Promise<void> {
  await page.getByRole('button', { name: `Actions for ${name}` }).click();
  await page.getByRole('menuitem', { name: item }).click();
}

test('creates, edits, pauses and deletes a monitor', async ({ page }) => {
  const errors = collectPageErrors(page);
  await createMonitor(page);

  await page
    .getByRole('navigation')
    .getByRole('link', { name: 'Monitors' })
    .first()
    .click();
  await choose(page, 'Aardvark API', 'Edit');
  await expect(page.getByLabel(/^URL/)).toHaveValue(
    'https://aardvark.example.com/health'
  );
  await page.getByLabel(/^Timeout/).fill('40000');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(
    page.getByText('Enter a whole number from 1 to 30,000.')
  ).toBeVisible();
  await page.getByLabel(/^Timeout/).fill('5000');
  await page.getByLabel(/^Name/).fill('Aardvark');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByText('Changes saved.')).toBeVisible();

  await page
    .getByRole('navigation')
    .getByRole('link', { name: 'Monitors' })
    .first()
    .click();
  const row = page.getByRole('listitem').filter({ hasText: 'Aardvark' });
  await choose(page, 'Aardvark', 'Pause');
  await expect(row).toHaveAttribute('data-state', 'paused');
  await choose(page, 'Aardvark', 'Resume');
  await expect(row).toHaveAttribute('data-state', 'unknown');

  await choose(page, 'Aardvark', 'Delete');
  const dialog = page.getByRole('dialog', { name: 'Delete Aardvark?' });
  await dialog.getByRole('button', { name: 'Delete monitor' }).click();
  await expect(dialog).toBeHidden();
  await expect(row).toBeHidden();
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/monitors/new');
    await page.getByRole('button', { name: 'Create monitor' }).click();
    await expect(page.getByText('Enter a name.')).toBeVisible();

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
