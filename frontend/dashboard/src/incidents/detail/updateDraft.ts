/** The update being written, and what the form says about it. */

import { errorMessage, getErrorCode } from '@webbpulse/api-client';

import type { Incident, IncidentStatus } from '../schemas';

/** The most characters an update may hold. */
export const MAX_UPDATE_LENGTH = 10_000;

/** An update being written. */
export interface UpdateDraft {
  /** The incident version it is written against. */
  readonly version: number;
  /** Where it leaves the incident. */
  readonly status: IncidentStatus;
  /** Whether the author picked that status, rather than keeping the incident's. */
  readonly isStatusChosen: boolean;
  /** Its Markdown. */
  readonly body: string;
}

/** Why an update was not posted, as the form shows it. */
export interface PostProblem {
  /** What went wrong. */
  readonly message: string;
  /** Whether reading the latest version is the way forward. */
  readonly isStale: boolean;
}

/**
 * Starts an update that keeps the incident's status.
 *
 * @param incident - The incident as last read.
 * @returns The empty draft.
 */
export function draftFor(
  incident: Pick<Incident, 'version' | 'status'>
): UpdateDraft {
  return {
    version: incident.version,
    status: incident.status,
    isStatusChosen: false,
    body: '',
  };
}

/**
 * Moves a draft onto a newer version of its incident, keeping the text and a
 * status the author picked. A status nobody picked follows the incident, so
 * the update does not undo the change made meanwhile.
 *
 * @param draft - The draft.
 * @param latest - The incident as just read.
 * @returns The draft against the newer version.
 */
export function rebase(
  draft: UpdateDraft,
  latest: Pick<Incident, 'version' | 'status'>
): UpdateDraft {
  return {
    ...draft,
    version: latest.version,
    status: draft.isStatusChosen ? draft.status : latest.status,
  };
}

/**
 * Words a refused update.
 *
 * @param error - The failure.
 * @returns The problem to show.
 */
export function describePostError(error: unknown): PostProblem {
  switch (getErrorCode(error)) {
    case 'VERSION_CONFLICT':
      return {
        message:
          'Someone updated this incident since you started writing, so nothing was posted. Load the latest and check that your update still holds; your text is kept.',
        isStale: true,
      };
    case 'INCIDENT_RESOLVED':
      return {
        message:
          'This incident is already resolved, so nothing was posted. Load the latest to see how it ended.',
        isStale: true,
      };
    default:
      return {
        message: errorMessage(error, 'The update could not be posted.'),
        isStale: false,
      };
  }
}
