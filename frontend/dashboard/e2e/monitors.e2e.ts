import { expect, test } from '@playwright/test';

import { collectPageErrors } from './console';

test('lists monitors with their state, target and interval', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/monitors');

  const checkout = page
    .getByRole('region', { name: 'Quiet' })
    .getByRole('listitem')
    .filter({ hasText: 'Checkout API' });
  await expect(checkout).toContainText('Up');
  await expect(checkout).toContainText('api.example.com/v2/checkout/health');
  await expect(checkout).toContainText('30s');
  await expect(checkout).toContainText('1 minute ago');
  await expect(checkout).toContainText('120 ms');

  await expect(page.getByTestId('monitor-count')).toHaveText(
    '25 shown, more to load'
  );

  await page.getByRole('button', { name: 'Load more monitors' }).click();
  const fresh = page
    .getByRole('region', { name: 'Waiting' })
    .getByRole('listitem')
    .filter({ hasText: 'EU edge (new)' });
  await expect(fresh).toContainText('Not checked yet');
  expect(errors).toEqual([]);
});

test('gives the exact time of the last check on focus', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 2400 });
  await page.goto('/monitors');

  const time = page
    .getByRole('listitem')
    .filter({ hasText: 'Checkout API' })
    .getByText('1 minute ago');
  await time.focus();

  await expect(page.getByRole('tooltip')).toContainText(/\d{1,2}:\d{2}/);
});

test('pages through every monitor', async ({ page }) => {
  await page.goto('/monitors');
  const more = page.getByRole('button', { name: 'Load more monitors' });

  await more.click();

  await expect(more).toBeHidden();
  await expect(page.getByTestId('monitor-count')).toHaveText('42 shown');
});

test('says all is quiet when nothing is down or degraded', async ({ page }) => {
  await page.goto('/monitors?fixture=quiet');

  await expect(page.getByTestId('quiet-night')).toContainText('All quiet.');
});

test('narrows the list by state and name, and keeps both in the address', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/monitors');
  const filters = page.getByRole('group', { name: 'Filters' });

  await filters.getByRole('button', { name: 'Up', exact: true }).click();
  await filters.getByRole('searchbox').fill('checkout api');

  await expect(page).toHaveURL(/state=up&q=checkout\+api/);
  await expect(page.getByRole('link', { name: 'Checkout API' })).toBeVisible();
  await expect(page.getByTestId('monitor-count')).toHaveText(/^1 /);

  await page.reload();
  await expect(filters.getByRole('searchbox')).toHaveValue('checkout api');
  await expect(
    filters.getByRole('button', { name: 'Up', exact: true })
  ).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('monitor-count')).toHaveText(/^1 /);

  await filters.getByRole('searchbox').fill('no such monitor');
  await expect(page.getByText('No monitors match')).toBeVisible();
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`in the ${colorScheme} theme`, () => {
    test.use({ colorScheme });

    test('sets a chosen chip apart from the others', async ({ page }) => {
      await page.goto('/monitors?state=down');
      const filters = page.getByRole('group', { name: 'Filters' });
      const colours = (name: string) =>
        filters.getByRole('button', { name, exact: true }).evaluate((chip) => {
          const { color, backgroundColor } = getComputedStyle(chip);
          return { color, backgroundColor };
        });

      const chosen = await colours('Down');
      const other = await colours('Paused');

      expect(chosen.backgroundColor).not.toBe(other.backgroundColor);
      expect(chosen.color).not.toBe(chosen.backgroundColor);
      expect(other.color).not.toBe(other.backgroundColor);
    });
  });
}

test('shows the empty state', async ({ page }) => {
  await page.goto('/monitors?fixture=empty');

  await expect(page.getByText('No monitors yet')).toBeVisible();
});

test('shows the error state with a retry', async ({ page }) => {
  await page.goto('/monitors?fixture=error');

  await expect(page.getByTestId('state-error')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('stacks each monitor without scrolling sideways', async ({ page }) => {
    await page.goto('/monitors');
    await expect(
      page.getByRole('link', { name: 'Checkout API' })
    ).toBeVisible();
    await expect(
      page.getByRole('button', { name: 'Paused', exact: true })
    ).toBeInViewport();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
