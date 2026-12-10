import { expect, test } from '@playwright/test';
import { statusFixture } from '../src/fixtures';

test('renders the published status document', async ({ page }) => {
  const dialogs: string[] = [];
  page.on('dialog', (dialog) => {
    dialogs.push(dialog.message());
    void dialog.dismiss();
  });
  await page.route('**/status.json', (route) =>
    route.fulfill({ json: statusFixture() })
  );

  await page.goto('/');

  await expect(page.getByTestId('overall-status')).toHaveText(
    'Some systems are degraded'
  );
  await expect(page).toHaveTitle('Acme status');
  await expect(page.getByTestId('component-mon-api')).toContainText('API');
  await expect(page.getByTestId('component-mon-web')).toContainText('Website');
  await expect(page.getByTestId('incident-inc-open')).toContainText(
    'Elevated API errors'
  );
  await expect(page.getByTestId('incident-inc-open')).toContainText(
    'bad deploy'
  );
  await expect(page.getByTestId('maintenance-mw-1')).toContainText(
    'Database upgrade'
  );
  expect(dialogs).toEqual([]);
});

test('shows an alert when status.json cannot be loaded', async ({ page }) => {
  await page.route('**/status.json', (route) => route.fulfill({ status: 503 }));

  await page.goto('/');

  await expect(page.getByRole('alert')).toHaveText(
    'This status page could not be loaded. Try again shortly.'
  );
});
