import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

/**
 * Opens the sign-up page signed out, fills it in and submits it.
 *
 * @param page - The page to drive.
 * @param email - The email, which picks how the fixture answers.
 */
async function signUp(page: Page, email: string): Promise<void> {
  await page.goto('/sign-up?auth=signed-out');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill('fixture password');
  await page.getByRole('button', { name: 'Sign up' }).click();
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`in the ${colorScheme} theme`, () => {
    test.use({ colorScheme });

    test('signs up and asks for the email to be confirmed', async ({
      page,
    }) => {
      const errors = collectPageErrors(page);
      await signUp(page, 'ada@example.com');

      await expect(
        page.getByRole('heading', { level: 1, name: 'Check your email' })
      ).toBeVisible();
      await page.getByRole('button', { name: 'Send a new link' }).click();
      await expect(page.getByText('a new link is on its way')).toBeVisible();
      expect(errors).toEqual([]);
    });
  });
}

test('says sign-up is not open while registration is closed', async ({
  page,
}) => {
  await signUp(page, 'closed@example.com');

  await expect(
    page.getByRole('heading', { level: 1, name: 'Sign-up is not open yet' })
  ).toBeVisible();
});

test('confirms an address from its link and leads to sign-in', async ({
  page,
}) => {
  await page.goto('/verify-email?auth=signed-out&token=fixture-link');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Email confirmed' })
  ).toBeVisible();
  await expect(page).toHaveURL('/verify-email?auth=signed-out');

  await page.getByRole('link', { name: 'Sign in' }).click();
  await expect(page).toHaveURL(/\/sign-in$/);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 } });

  test('fits the sign-up form and the dead link page', async ({ page }) => {
    await page.goto('/sign-up?auth=signed-out');
    await expect(page.getByRole('button', { name: 'Sign up' })).toBeInViewport({
      ratio: 1,
    });

    await page.goto('/verify-email?auth=signed-out&token=dead');
    await expect(
      page.getByRole('heading', { name: 'This link no longer works' })
    ).toBeVisible();
    await expect(
      page.getByRole('button', { name: 'Send a new link' })
    ).toBeInViewport({ ratio: 1 });
  });
});
