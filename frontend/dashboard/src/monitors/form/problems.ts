/** What the dashboard says when the API refuses a change to a monitor. */

import {
  ApiError,
  errorMessage,
  getErrorCode,
  getWebbPulseError,
} from '@webbpulse/api-client';
import { z } from 'zod';

import type { DraftErrors, MonitorDraft } from './draft';

/** What a stale version is answered with, wherever the change was made. */
export const CHANGED_ELSEWHERE = 'This monitor was changed elsewhere';

/** A refused save, as the form shows it. */
export interface SaveProblem {
  /** What to show above the form, or null when the fields say it all. */
  readonly message: string | null;
  /** What to show under each field the API refused. */
  readonly fields: DraftErrors;
  /** Whether reading the latest version is the way forward. */
  readonly isStale: boolean;
}

/** The entries of a 422's `details`. */
const detailsSchema = z.array(
  z.object({ field: z.string(), message: z.string() })
);

/**
 * The input each API field is typed into. The API vets the target on the
 * whole check, so an error on `check` itself is about the URL.
 */
const INPUT_OF_FIELD: ReadonlyMap<string, keyof MonitorDraft> = new Map([
  ['name', 'name'],
  ['interval_s', 'interval'],
  ['threshold', 'threshold'],
  ['check', 'url'],
  ['check.url', 'url'],
  ['check.method', 'method'],
  ['check.timeout_ms', 'timeoutMs'],
  ['check.follow_redirects', 'followRedirects'],
  ['check.max_latency_ms', 'maxLatencyMs'],
  ['check.headers', 'headers'],
  ['check.expected_status', 'expectedStatus'],
  ['check.assertion', 'bodyCheck'],
  ['check.assertion.keyword.keyword', 'keyword'],
  ['check.assertion.json_path.path', 'jsonPath'],
  ['check.assertion.json_path.equals', 'jsonEquals'],
] satisfies [string, keyof MonitorDraft][]);

/**
 * Finds the input an API field is typed into. Every entry of the expected
 * status list shares one input.
 *
 * @param field - The dotted path of the field.
 * @returns The input, or undefined when none shows the field.
 */
function inputOf(field: string): keyof MonitorDraft | undefined {
  return INPUT_OF_FIELD.get(
    field.replace(/^check\.expected_status\..*$/, 'check.expected_status')
  );
}

/**
 * Turns a validator's message into a sentence.
 *
 * @param message - The message, such as `Value error, port 22 is not allowed`.
 * @returns The sentence.
 */
function asSentence(message: string): string {
  const text = message.replace(/^Value error, /, '');
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}${/[.!?]$/.test(text) ? '' : '.'}`;
}

/**
 * Sorts the entries of a 422 onto the inputs they are about. The first entry
 * for an input is kept, and those no input shows are worded for the form.
 *
 * @param error - The failure.
 * @returns The problem, or null when the failure names no field.
 */
function describeRefusedFields(error: unknown): SaveProblem | null {
  if (!(error instanceof ApiError) || error.status !== 422) {
    return null;
  }
  const details = detailsSchema.safeParse(getWebbPulseError(error).details);
  if (!details.success || details.data.length === 0) {
    return null;
  }
  const fields: DraftErrors = {};
  const others: string[] = [];
  for (const { field, message } of details.data) {
    const input = inputOf(field);
    if (input === undefined) {
      others.push(`${field}: ${asSentence(message)}`);
    } else {
      fields[input] ??= asSentence(message);
    }
  }
  return {
    message: others.length === 0 ? null : others.join(' '),
    fields,
    isStale: false,
  };
}

/**
 * Whether the API answered that the monitor does not exist.
 *
 * @param error - The failure.
 * @returns True for a 404.
 */
export function isMissing(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/**
 * Whether the API answered that the monitor changed since it was read.
 *
 * @param error - The failure.
 * @returns True for a version conflict.
 */
export function isVersionConflict(error: unknown): boolean {
  return getErrorCode(error) === 'VERSION_CONFLICT';
}

/**
 * What is left of a problem once the form is edited: a stale version stays
 * until it is reloaded, and a refused field until that field changes.
 *
 * @param problem - The problem shown, or null.
 * @param before - The values it was shown for.
 * @param after - The values after the edit.
 * @returns The problem still worth showing, or null.
 */
export function problemAfterEdit(
  problem: SaveProblem | null,
  before: MonitorDraft,
  after: MonitorDraft
): SaveProblem | null {
  if (problem === null || problem.isStale) {
    return problem;
  }
  const inputs = [...new Set(INPUT_OF_FIELD.values())];
  const fields: DraftErrors = Object.fromEntries(
    inputs.flatMap((input) =>
      problem.fields[input] !== undefined && before[input] === after[input]
        ? [[input, problem.fields[input]]]
        : []
    )
  );
  return Object.keys(fields).length === 0
    ? null
    : { message: null, fields, isStale: false };
}

/**
 * Words a refused save.
 *
 * @param error - The failure.
 * @returns The problem to show.
 */
export function describeSaveError(error: unknown): SaveProblem {
  const refused = describeRefusedFields(error);
  if (refused !== null) {
    return refused;
  }
  if (isVersionConflict(error)) {
    return {
      message: `${CHANGED_ELSEWHERE}, so nothing was saved. Reloading replaces your edits.`,
      fields: {},
      isStale: true,
    };
  }
  return {
    message: isMissing(error)
      ? 'This monitor no longer exists. It may have been deleted.'
      : errorMessage(error, 'The monitor could not be saved. Try again.'),
    fields: {},
    isStale: false,
  };
}
