import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('declares an incident and opens it', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/incidents');
  await page.getByRole('link', { name: 'Declare incident' }).click();

  await page.getByRole('textbox', { name: /^Title/ }).fill('Sign-in fails');
  await page.getByRole('combobox', { name: 'Severity' }).click();
  await page.getByRole('option', { name: 'Critical' }).click();
  await page
    .getByRole('textbox', { name: /^First update/ })
    .fill('We are looking into it.');
  await page.getByRole('checkbox', { name: 'Auth service' }).click();
  await page.getByRole('button', { name: 'Declare incident' }).click();

  await expect(
    page.getByRole('heading', { level: 1, name: 'Sign-in fails' })
  ).toBeVisible();
  await expect(
    page.getByRole('list', { name: 'Updates' }).getByRole('listitem')
  ).toContainText('We are looking into it.');
  await page.getByRole('link', { name: 'Incidents' }).last().click();
  await expect(page.getByRole('tab', { name: 'Open 4' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Sign-in fails' })).toBeVisible();
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`the declare form fits a phone in ${colorScheme}`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.emulateMedia({ colorScheme });
    await page.goto('/incidents/new');
    await expect(
      page.getByRole('checkbox', { name: 'Auth service' })
    ).toBeVisible();

    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      colorScheme
    );
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
    const { pageHeight, formEnd } = await page.evaluate(() => ({
      pageHeight: document.documentElement.scrollHeight,
      formEnd:
        (document.querySelector('form')?.getBoundingClientRect().bottom ?? 0) +
        window.scrollY,
    }));
    expect(pageHeight - formEnd).toBeLessThan(200);
  });
}
