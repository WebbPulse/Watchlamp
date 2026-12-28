/** How a fixture answers: after a delay, or with the API's error envelope. */

import { ApiError } from '@webbpulse/api-client';

/** The error a fixture answers with. */
export interface FixtureErrorOptions {
  /** The HTTP status. */
  readonly status: number;
  /** The error code. */
  readonly code: string;
  /** The human readable message. */
  readonly message: string;
  /** The path that failed. */
  readonly path: string;
  /** The HTTP method of the call. Defaults to `GET`. */
  readonly method?: string;
}

/**
 * Waits before a fixture answers, and rejects if the caller aborts first.
 *
 * @param delayMs - How long to wait.
 * @param signal - Aborts the wait.
 * @returns A promise that settles after the delay.
 */
export function settle(delayMs: number, signal?: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted === true) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = setTimeout(resolve, delayMs);
    signal?.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    });
  });
}

/**
 * Builds the error the API returns, in its `ErrorResponse` envelope.
 *
 * @param options - The status, code, message, path and method.
 * @returns The error.
 */
export function fixtureError({
  status,
  code,
  message,
  path,
  method = 'GET',
}: FixtureErrorOptions): ApiError {
  return new ApiError({
    status,
    statusText: code,
    method,
    url: `fixture:${path}`,
    body: {
      success: false,
      status,
      error_code: code,
      message,
      request_id: 'fixture',
    },
  });
}
