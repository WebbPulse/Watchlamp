import { expect, test, type Page } from '@playwright/test';

import { collectPageErrors } from './console';

/**
 * Finds a channel's row on the alerts page.
 *
 * @param page - The page.
 * @param name - The channel's name.
 * @returns The row.
 */
function channelRow(page: Page, name: string) {
  return page
    .getByTestId('page-alerts')
    .getByRole('listitem')
    .filter({ hasText: name });
}

test('turns channels on and off and deletes one', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/alerts');

  const stopped = channelRow(page, 'Incident webhook');
  await expect(stopped).toContainText('refused the delivery with 410');
  await stopped.getByRole('switch').click();
  await expect(stopped).not.toContainText('turned this channel off');
  await expect(stopped.getByRole('switch')).toBeChecked();

  await page.getByRole('button', { name: 'Delete Platform team' }).click();
  await page.getByRole('button', { name: 'Delete channel' }).click();
  await expect(channelRow(page, 'Platform team')).toHaveCount(0);
  await expect(page.getByTestId('channel-count')).toHaveText('3 channels');
  expect(errors).toEqual([]);
});

for (const colorScheme of ['light', 'dark'] as const) {
  test(`draws the channels in the ${colorScheme} theme`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.goto('/alerts');

    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      colorScheme
    );
    await expect(channelRow(page, 'On-call email')).toBeVisible();
  });
}

for (const width of [390, 1152]) {
  test(`fits a ${String(width)} pixel wide window`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/alerts');
    await expect(channelRow(page, 'Incident webhook')).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(overflow).toBeLessThanOrEqual(0);
  });
}

test('adds an email channel and resends a confirmation', async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto('/alerts');
  await page.getByRole('button', { name: 'Add channel' }).click();
  await page.getByRole('menuitem', { name: 'Email' }).click();

  await page.getByLabel('Name').fill('Night shift');
  await page.getByLabel('Add a recipient').fill('night@example.com');
  await page.getByLabel('Add a recipient').press('Enter');
  await page.getByRole('button', { name: 'Add channel' }).click();

  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Night shift'
  );
  await page
    .getByRole('button', { name: 'Resend confirmation to night@example.com' })
    .click();
  await expect(
    page.getByText('Confirmation email sent to night@example.com.')
  ).toBeVisible();

  await page.getByRole('link', { name: 'All alert channels' }).click();
  await expect(channelRow(page, 'Night shift')).toContainText(
    '0 of 1 confirmed'
  );
  expect(errors).toEqual([]);
});

test('adds a webhook channel and never shows its secrets again', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/alerts/new/webhook');

  await page.getByLabel('Name').fill('Pager');
  await page.getByLabel('URL').fill('https://hooks.example.com/in/token');
  await page.getByLabel('Signing secret').fill('a signing secret for tests');
  await page.getByRole('button', { name: 'Add channel' }).click();

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Pager');
  await expect(
    page.getByRole('button', { name: 'Replace Signing secret' })
  ).toBeVisible();
  const html = await page.content();
  expect(html).not.toContain('hooks.example.com');
  expect(html).not.toContain('a signing secret for tests');

  await page.getByRole('button', { name: 'Replace URL' }).click();
  await expect(page.getByLabel('URL', { exact: true })).toHaveValue('');
  expect(errors).toEqual([]);
});

test('adds a Standupless channel and never shows its key again', async ({
  page,
}) => {
  const errors = collectPageErrors(page);
  await page.goto('/alerts/new/standupless');

  await page.getByLabel('Name').fill('On-call');
  await page.getByLabel('Integration key').fill('integration-key-for-tests');
  await page.getByRole('button', { name: 'Add channel' }).click();

  await expect(page.getByRole('heading', { level: 1 })).toHaveText('On-call');
  await expect(
    page.getByRole('button', { name: 'Replace Integration key' })
  ).toBeVisible();
  expect(await page.content()).not.toContain('integration-key-for-tests');
  expect(errors).toEqual([]);
});
