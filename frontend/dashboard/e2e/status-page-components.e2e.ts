import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

const EDITOR = '/status-pages/page_storefront';

/**
 * The monitors in the editor, in order.
 *
 * @param page - The browser page.
 * @returns The rows.
 */
function rows(page: Page) {
  return page.getByRole('list', { name: 'Components' }).locator('> li');
}

/**
 * Checks the order of the editor's rows by their monitors.
 *
 * @param page - The browser page.
 * @param names - The expected monitor names.
 */
async function expectOrder(page: Page, names: readonly string[]) {
  await expect
    .poll(() =>
      rows(page).evaluateAll((items) =>
        items.map((item) => item.getAttribute('aria-label'))
      )
    )
    .toEqual(names);
}

test('adds, names, groups and saves a component', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto(EDITOR);

  await page.getByRole('button', { name: 'Add a monitor' }).click();
  await page
    .getByRole('combobox', { name: 'Search monitors' })
    .fill('payments');
  await page.getByRole('option', { name: /Payments webhook receiver/ }).click();
  const added = page.getByRole('listitem', {
    name: 'Payments webhook receiver',
  });
  await added.getByLabel('Public name').fill('Payments');
  await added.getByLabel('Group').fill('Shopping');
  await page.getByRole('button', { name: 'Save components' }).click();

  await expect(page.getByText('Saved.')).toBeVisible();
  const preview = page.getByTestId('component-preview');
  await expect(preview).toContainText('Payments');
  await expect(preview).not.toContainText('webhook');
  await page.getByRole('link', { name: 'Status pages' }).click();
  await expect(
    page.getByRole('listitem').filter({ hasText: 'Example Store status' })
  ).toContainText('5 components');
  expect(errors).toEqual([]);
});

test('reorders from the keyboard and keeps focus', async ({ page }) => {
  await page.goto(EDITOR);
  const down = page.getByRole('button', { name: 'Move Marketing site down' });

  await down.focus();
  await page.keyboard.press('Enter');
  await expect(down).toBeFocused();
  await page.keyboard.press('Enter');

  await expectOrder(page, [
    'Checkout API',
    'Search',
    'Marketing site',
    'Auth service',
  ]);
  await expect(down).toBeFocused();
});

test('reorders by dragging', async ({ page }) => {
  await page.goto(EDITOR);
  await expectOrder(page, [
    'Marketing site',
    'Checkout API',
    'Search',
    'Auth service',
  ]);
  const handle = rows(page).nth(2).getByTestId('component-handle');
  await handle.scrollIntoViewIfNeeded();
  const from = (await handle.boundingBox())!;
  const first = (await rows(page).first().boundingBox())!;

  await page.mouse.move(from.x + 4, from.y + 4);
  await page.mouse.down();
  await page.mouse.move(from.x + 4, first.y + 2, { steps: 5 });
  await page.mouse.up();

  await expectOrder(page, [
    'Search',
    'Marketing site',
    'Checkout API',
    'Auth service',
  ]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`fits a phone in the ${colorScheme} theme`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto(EDITOR);
    await expect(rows(page)).toHaveCount(4);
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
