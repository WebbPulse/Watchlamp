import { expect, test } from '@playwright/test';

import { API_BASE_URL } from './build';
import { collectPageErrors } from './console';

test('renders the dashboard frame bound to the configured API', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/');

  const shell = page.getByTestId('page-dashboard');
  await expect(shell).toBeVisible();
  await expect(shell).toHaveAttribute('data-api-base-url', API_BASE_URL);
  await expect(page).toHaveURL(/\/monitors$/);
  await expect(
    page.getByRole('link', { name: 'Watchlamp home' })
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test('marks fixture data on every page', async ({ page }) => {
  await page.goto('/incidents');

  await expect(page.getByTestId('fixture-badge')).toHaveText('Fixture data');
  await expect(page.getByRole('note')).toContainText('Fixture data.');
});

test('navigates between sections', async ({ page }) => {
  await page.goto('/');
  const nav = page.getByRole('navigation', { name: 'Primary' });

  await nav.getByRole('link', { name: 'Maintenance' }).click();

  await expect(page).toHaveURL(/\/maintenance$/);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Maintenance' })
  ).toBeVisible();
  await expect(nav.getByRole('link', { name: 'Maintenance' })).toHaveAttribute(
    'aria-current',
    'page'
  );
});

test('switches the theme', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
  await page.goto('/');
  const root = page.locator('html');
  await expect(root).toHaveAttribute('data-theme', 'light');

  const toggle = page.getByRole('button', { name: /theme/i });
  await toggle.click();
  await expect(toggle).toHaveAccessibleName('Light theme');
  await toggle.click();

  await expect(toggle).toHaveAccessibleName('Dark theme');
  await expect(root).toHaveAttribute('data-theme', 'dark');
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('folds the navigation into a menu', async ({ page }) => {
    await page.goto('/');
    const nav = page.getByRole('navigation', { name: 'Primary' });
    const menu = page.getByRole('button', { name: 'Menu' });

    await expect(nav).toBeHidden();
    await menu.click();
    await expect(menu).toHaveAttribute('aria-expanded', 'true');
    await nav.getByRole('link', { name: 'Settings' }).click();

    await expect(page).toHaveURL(/\/settings$/);
    await expect(nav).toBeHidden();
  });
});
