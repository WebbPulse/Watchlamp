/**
 * The keys status page reads are cached under.
 */

import type { DataSource } from '../config';

/**
 * The key the status page list is cached under.
 *
 * @param source - The source the client reads from.
 * @returns The key.
 */
export function statusPagesKey(source: DataSource): readonly string[] {
  return ['status-pages', source];
}

/**
 * The key one status page is cached under.
 *
 * @param source - The source the client reads from.
 * @param pageId - The status page's ID.
 * @returns The key.
 */
export function statusPageKey(
  source: DataSource,
  pageId: string
): readonly string[] {
  return ['status-page', source, pageId];
}
