import { ApiError } from '@webbpulse/api-client';

/**
 * Whether a read failed because the monitor does not exist.
 *
 * @param error - The read's error.
 * @returns True for a 404 from the API.
 */
export function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}
