import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

/**
 * Fills in the sign-in form and submits it.
 *
 * @param page - The page showing the form.
 * @param email - The email, which picks how the fixture answers.
 */
async function signIn(page: Page, email: string): Promise<void> {
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill('fixture');
  await page.getByRole('button', { name: 'Sign in' }).click();
}

test('signs in, returns to the page asked for and signs out', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/incidents?auth=signed-out');
  await expect(page).toHaveURL(/\/sign-in$/);

  await signIn(page, 'ada@example.com');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Incidents' })
  ).toBeVisible();

  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page).toHaveURL(/\/sign-in$/);
  await expect(page.getByText('You are signed out.')).toBeVisible();
  expect(errors).toEqual([]);
});

test('says why a sign-in was refused', async ({ page }) => {
  await page.goto('/?auth=signed-out');

  await signIn(page, 'wrong@example.com');
  await expect(page.getByRole('alert')).toContainText('do not match');

  await signIn(page, 'locked@example.com');
  await expect(page.getByRole('alert')).toContainText('Too many attempts');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 740 } });

  test('fits the header and the form', async ({ page }) => {
    await page.goto('/');
    const signOut = page.getByRole('button', { name: 'Sign out' });
    await expect(signOut).toBeInViewport({ ratio: 1 });

    await signOut.click();
    await expect(page.getByLabel('Email')).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeInViewport({
      ratio: 1,
    });
  });
});
