import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`in the ${colorScheme} theme`, () => {
    test.use({ colorScheme });

    test('asks for a reset link from the sign-in page', async ({ page }) => {
      const errors = collectPageErrors(page);
      await page.goto('/sign-in?auth=signed-out');
      await page.getByRole('link', { name: 'Forgot your password?' }).click();
      await page.getByLabel('Email').fill('ada@example.com');
      await page.getByRole('button', { name: 'Send the link' }).click();

      await expect(
        page.getByText('If that address has an account')
      ).toBeVisible();
      expect(errors).toEqual([]);
    });
  });
}

test('sets a new password from a link and leads to sign-in', async ({
  page,
}) => {
  await page.goto('/reset-password?auth=signed-out&token=fixture-link');
  await expect(page).toHaveURL('/reset-password?auth=signed-out');
  await page.getByLabel('New password').fill('fixture password');
  await page.getByRole('button', { name: 'Set password' }).click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Password changed' })
  ).toBeVisible();

  await page.getByRole('link', { name: 'Sign in' }).click();
  await expect(page).toHaveURL(/\/sign-in$/);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 } });

  test('fits both forms and the dead link page', async ({ page }) => {
    await page.goto('/forgot-password?auth=signed-out');
    await expect(
      page.getByRole('button', { name: 'Send the link' })
    ).toBeInViewport({ ratio: 1 });

    await page.goto('/reset-password?auth=signed-out&token=dead');
    await page.getByLabel('New password').fill('fixture password');
    const submit = page.getByRole('button', { name: 'Set password' });
    await expect(submit).toBeInViewport({ ratio: 1 });
    await submit.click();
    await expect(
      page.getByRole('link', { name: 'Get a new link' })
    ).toBeInViewport({ ratio: 1 });
  });
});
