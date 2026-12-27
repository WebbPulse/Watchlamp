import { expect, test } from '@playwright/test';
import { statusFixture } from '../src/fixtures';

const SHORTLY_AFTER_RENDER = new Date('2026-12-09T12:05:00Z');
const DAYS_AFTER_RENDER = new Date('2026-12-12T12:00:00Z');

test.beforeEach(async ({ page }) => {
  await page.clock.setFixedTime(SHORTLY_AFTER_RENDER);
});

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

test('shows a retrying alert when status.json cannot be loaded, and recovers', async ({
  page,
}) => {
  let available = false;
  await page.route('**/status.json', (route) =>
    available
      ? route.fulfill({ json: statusFixture() })
      : route.fulfill({ status: 503 })
  );

  await page.goto('/');

  const alert = page.getByRole('alert');
  await expect(alert).toContainText(
    'This status page could not be loaded. Retrying automatically.'
  );
  available = true;
  await alert.getByRole('button', { name: 'Retry' }).click();

  await expect(page.getByTestId('overall-status')).toHaveText(
    'Some systems are degraded'
  );
  await expect(page.getByRole('alert')).toHaveCount(0);
});

for (const code of [403, 404]) {
  test(`shows a not-found page when status.json answers ${code}`, async ({
    page,
  }) => {
    await page.route('**/status.json', (route) =>
      route.fulfill({ status: code })
    );

    await page.goto('/');

    await expect(
      page.getByRole('heading', { level: 1, name: 'Status page not found' })
    ).toBeVisible();
    await expect(page).toHaveTitle('Status page not found');
    await expect(page.getByRole('alert')).toHaveCount(0);
  });
}

test('keeps the last status with a retrying banner when a refresh fails', async ({
  page,
}) => {
  await page.clock.install({ time: SHORTLY_AFTER_RENDER });
  let reachable = true;
  await page.route('**/status.json', (route) =>
    reachable ? route.fulfill({ json: statusFixture() }) : route.abort()
  );

  await page.goto('/');
  await expect(page.getByTestId('overall-status')).toHaveText(
    'Some systems are degraded'
  );
  reachable = false;
  await page.clock.runFor(61_000);

  await expect(page.getByTestId('refresh-failed')).toContainText(
    "Couldn't load the latest status. Last updated 1 minute ago; retrying."
  );
  await expect(page.getByTestId('overall-status')).toHaveText(
    'Some systems are degraded'
  );
});

test('warns when the published status is stale', async ({ page }) => {
  await page.clock.setFixedTime(DAYS_AFTER_RENDER);
  await page.route('**/status.json', (route) =>
    route.fulfill({ json: statusFixture() })
  );

  await page.goto('/');

  await expect(page.getByTestId('stale-status')).toHaveText(
    'This status may be out of date: it was last published 3 days ago.'
  );
});

test('walks the uptime days with the keyboard on desktop', async ({ page }) => {
  await page.route('**/status.json', (route) =>
    route.fulfill({ json: statusFixture() })
  );
  await page.goto('/');
  const api = page.getByTestId('component-mon-api');
  const detail = page.getByTestId('day-detail-mon-api');

  await api.getByRole('button', { name: '2026-12-09: 98.50%' }).focus();
  await expect(detail).toContainText('98.50% uptime');
  await expect(detail).toContainText('Elevated API errors');

  await page.keyboard.press('ArrowLeft');
  await expect(
    api.getByRole('button', { name: '2026-12-08: 100.00%' })
  ).toBeFocused();
  await expect(detail).toContainText('No incidents');

  await page.keyboard.press('Home');
  await expect(detail).toContainText('No data recorded');
  await expect(detail).toContainText('are not published on this page.');

  await page.keyboard.press('Escape');
  await expect(detail).toHaveCount(0);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 375, height: 812 }, hasTouch: true });

  test('taps a day to read its detail', async ({ page }) => {
    await page.route('**/status.json', (route) =>
      route.fulfill({ json: statusFixture() })
    );
    await page.goto('/');
    const web = page.getByTestId('component-mon-web');

    await web.getByRole('button', { name: '2026-12-01: 100.00%' }).tap();

    const detail = page.getByTestId('day-detail-mon-web');
    await expect(detail).toContainText('Website slow');
    const box = await detail.boundingBox();
    expect(box).not.toBeNull();
    expect((box?.x ?? -1) >= 0).toBe(true);
    expect((box?.x ?? 0) + (box?.width ?? 0) <= 375).toBe(true);

    await page.getByRole('heading', { name: 'Components' }).tap();
    await expect(detail).toHaveCount(0);
  });
});
