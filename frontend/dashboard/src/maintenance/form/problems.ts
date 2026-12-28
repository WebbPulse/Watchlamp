/** What the maintenance form says when the API refuses a save or a cancel. */

import { ApiError, errorMessage, getErrorCode } from '@webbpulse/api-client';

import { MAX_WINDOW_DAYS } from './draft';

/** A refused save, as the form shows it. */
export interface SaveProblem {
  /** What went wrong. */
  readonly message: string;
  /** Where to show it: under the end time, or above the form. */
  readonly place: 'endsAt' | 'form';
  /** Whether reading the latest version is the way forward. */
  readonly isStale: boolean;
}

/**
 * Whether the API answered that the window does not exist.
 *
 * @param error - The failure.
 * @returns True for a 404.
 */
export function isMissing(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/**
 * Words a refused save.
 *
 * @param error - The failure.
 * @returns The problem to show.
 */
export function describeSaveError(error: unknown): SaveProblem {
  const code = getErrorCode(error);
  if (code === 'VERSION_CONFLICT') {
    return {
      message:
        'Someone changed this window since you opened it, so nothing was saved. Loading the latest version replaces your edits.',
      place: 'form',
      isStale: true,
    };
  }
  if (code === 'INVALID_WINDOW') {
    return {
      message: `The end must be after the start, and at most ${MAX_WINDOW_DAYS} days later.`,
      place: 'endsAt',
      isStale: false,
    };
  }
  return {
    message: isMissing(error)
      ? 'This maintenance window no longer exists. It may have been cancelled.'
      : errorMessage(error, 'The maintenance window could not be saved.'),
    place: 'form',
    isStale: false,
  };
}
