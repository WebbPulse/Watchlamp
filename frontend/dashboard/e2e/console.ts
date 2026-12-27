import type { Page } from '@playwright/test';

/**
 * Collects every console error and uncaught exception the page raises, so a
 * test can assert the page ran clean.
 *
 * @param page - The page to watch.
 * @returns The list the errors are appended to.
 */
export function collectPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') {
      errors.push(message.text());
    }
  });
  page.on('pageerror', (error) => {
    errors.push(error.message);
  });
  return errors;
}
