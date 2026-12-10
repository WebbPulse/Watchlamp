import { expect, test } from '@playwright/test';
import { API_BASE_URL } from './build';

test('renders the dashboard shell bound to the configured API', async ({
  page,
}) => {
  await page.goto('/');

  const shell = page.getByTestId('page-dashboard');
  await expect(shell).toBeVisible();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Watchlamp' })
  ).toBeVisible();
  await expect(shell).toHaveAttribute('data-api-base-url', API_BASE_URL);
});
