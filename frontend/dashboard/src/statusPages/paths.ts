/** Where the dashboard lists the org's status pages. */
export const STATUS_PAGES_PATH = '/status-pages';

/**
 * Where the dashboard shows one status page.
 *
 * @param pageId - The status page's ID.
 * @returns The path.
 */
export function statusPagePath(pageId: string): string {
  return `${STATUS_PAGES_PATH}/${encodeURIComponent(pageId)}`;
}
