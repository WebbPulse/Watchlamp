/**
 * Setting and removing a status page's custom domain.
 */

import { getErrorCode } from '@webbpulse/api-client';
import {
  invalidateQueries,
  setPolledQueryData,
} from '@webbpulse/api-client/react';

import { useWatchlampApi } from '../../api/context';
import type { StatusPage, StatusPageDetail } from '../../api/schemas';
import { statusPageKey, statusPagesKey } from '../queryKeys';

/**
 * Whether a change was refused because the page changed since it was read.
 *
 * @param error - What the change failed with.
 * @returns True for a version conflict.
 */
export function isVersionConflict(error: unknown): boolean {
  return getErrorCode(error) === 'VERSION_CONFLICT';
}

/**
 * Builds the call that changes a page's custom domain. The page is read again
 * after the change, because only a read says what the domain still needs.
 *
 * @param page - The status page as last read.
 * @returns A call that stores a domain, or removes it when given null, and
 *   rejects with the API's error when it is refused.
 */
export function useCustomDomain(
  page: StatusPageDetail
): (domain: string | null) => Promise<void> {
  const api = useWatchlampApi();
  const key = statusPageKey(api.source, page.page_id);

  /**
   * Reads the page after a change.
   *
   * @param stored - The page as the change left it.
   * @returns The page with its domain's state, or without one when the read
   *   failed.
   */
  async function readBack(stored: StatusPage): Promise<StatusPageDetail> {
    try {
      return await api.statusPages.get(stored.page_id);
    } catch {
      return { ...stored, custom_domain_status: null };
    }
  }

  return async (domain) => {
    try {
      const stored = await api.statusPages.update(page.page_id, {
        version: page.version,
        custom_domain: domain,
      });
      setPolledQueryData(key, await readBack(stored));
      invalidateQueries(statusPagesKey(api.source));
    } catch (error) {
      if (isVersionConflict(error)) {
        invalidateQueries(key);
      }
      throw error;
    }
  };
}
