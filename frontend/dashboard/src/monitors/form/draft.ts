/** What the monitor form holds, checks and sends. */

import type { HttpMethod, Monitor } from '../../api/schemas';
import type { MonitorCreate, MonitorUpdate } from '../schemas';
import {
  checkExpectations,
  EMPTY_EXPECTATIONS,
  expectationsFrom,
  type ExpectationDraft,
} from './expectations';
import { checkHeaders, headerRowsFrom, type HeaderRow } from './headerRows';
import { checkTarget, hasNewOrigin } from './target';

/** The longest name the API takes. */
export const MAX_NAME_LENGTH = 200;

/** The most failed checks in a row a monitor can wait for. */
export const MAX_THRESHOLD = 10;

/** The longest a check may wait for its answer, in milliseconds. */
export const MAX_TIMEOUT_MS = 30_000;

/** The form's values as the inputs hold them. */
export interface MonitorDraft extends ExpectationDraft {
  /** The monitor's name. */
  readonly name: string;
  /** The HTTP method. */
  readonly method: HttpMethod;
  /** The URL to check. */
  readonly url: string;
  /** Seconds between checks. */
  readonly interval: Monitor['interval_s'];
  /** How many failed checks in a row mark it down. */
  readonly threshold: string;
  /** How long a check waits, in milliseconds. */
  readonly timeoutMs: string;
  /** Whether a check follows redirects. */
  readonly followRedirects: boolean;
  /** Slower than this is degraded, in milliseconds; empty for no limit. */
  readonly maxLatencyMs: string;
  /** The request headers, holding no stored value. */
  readonly headers: readonly HeaderRow[];
}

/** The message under each field that needs fixing. */
export type DraftErrors = Partial<Record<keyof MonitorDraft, string>>;

/** A checked draft: what to send, or what to fix. */
export type CheckedDraft =
  | { readonly body: MonitorCreate; readonly errors: null }
  | { readonly body: null; readonly errors: DraftErrors };

/** The form before anything is typed, holding the API's own defaults. */
export const EMPTY_DRAFT: MonitorDraft = {
  name: '',
  method: 'GET',
  url: '',
  interval: 300,
  threshold: '2',
  timeoutMs: '10000',
  followRedirects: false,
  maxLatencyMs: '',
  headers: [],
  ...EMPTY_EXPECTATIONS,
};

/**
 * Fills the form from a stored monitor.
 *
 * @param monitor - The monitor.
 * @returns The draft.
 */
export function draftFrom(monitor: Monitor): MonitorDraft {
  const { check } = monitor;
  return {
    name: monitor.name,
    method: check.method,
    url: check.url,
    interval: monitor.interval_s,
    threshold: String(monitor.threshold),
    timeoutMs: String(check.timeout_ms),
    followRedirects: check.follow_redirects,
    maxLatencyMs:
      check.max_latency_ms === null ? '' : String(check.max_latency_ms),
    headers: headerRowsFrom(check.headers),
    ...expectationsFrom(check),
  };
}

/**
 * Whether the draft's URL has left the origin the stored header values are
 * sent to.
 *
 * @param draft - The draft.
 * @param stored - The monitor being edited, or null for a new one.
 * @returns True when the API would refuse to keep those values.
 */
export function leavesOrigin(
  draft: MonitorDraft,
  stored: Monitor | null
): boolean {
  return stored !== null && hasNewOrigin(stored.check.url, draft.url.trim());
}

/**
 * Reads a whole number within bounds from an input.
 *
 * @param value - What the input holds.
 * @param min - The smallest number allowed.
 * @param max - The largest number allowed.
 * @returns The number, or null when it is not one the API takes.
 */
function wholeNumber(value: string, min: number, max: number): number | null {
  const trimmed = value.trim();
  const number = Number(trimmed);
  return /^\d+$/.test(trimmed) && number >= min && number <= max
    ? number
    : null;
}

/**
 * Checks a draft against the API's own limits. Header rows that need fixing
 * hold the body back but are worded by {@link checkHeaders}, per row. The parts of a stored check
 * that the form does not show are sent back as they were read, because the
 * API replaces a check as a whole.
 *
 * @param draft - The draft.
 * @param stored - The monitor being edited, or null for a new one.
 * @returns The whole monitor to send, or the errors to show.
 */
export function checkDraft(
  draft: MonitorDraft,
  stored: Monitor | null
): CheckedDraft {
  const expectations = checkExpectations(draft);
  const { headers } = checkHeaders(draft.headers, leavesOrigin(draft, stored));
  const errors: DraftErrors = { ...expectations.errors };
  const name = draft.name.trim();
  const url = draft.url.trim();
  if (name === '') {
    errors.name = 'Enter a name.';
  } else if (Array.from(name).length > MAX_NAME_LENGTH) {
    errors.name = `Use at most ${MAX_NAME_LENGTH} characters.`;
  }
  const urlError = checkTarget(url);
  if (urlError !== null) {
    errors.url = urlError;
  }
  const threshold = wholeNumber(draft.threshold, 1, MAX_THRESHOLD);
  if (threshold === null) {
    errors.threshold = `Enter a whole number from 1 to ${MAX_THRESHOLD}.`;
  }
  const timeoutMs = wholeNumber(draft.timeoutMs, 1, MAX_TIMEOUT_MS);
  if (timeoutMs === null) {
    errors.timeoutMs = `Enter a whole number from 1 to ${MAX_TIMEOUT_MS.toLocaleString('en')}.`;
  }
  const hasLatencyLimit = draft.maxLatencyMs.trim() !== '';
  const maxLatencyMs = hasLatencyLimit
    ? wholeNumber(draft.maxLatencyMs, 1, Number.MAX_SAFE_INTEGER)
    : null;
  if (hasLatencyLimit && maxLatencyMs === null) {
    errors.maxLatencyMs =
      'Enter a whole number of at least 1, or leave it empty.';
  }
  if (
    threshold === null ||
    timeoutMs === null ||
    expectations.check === null ||
    headers === null ||
    Object.keys(errors).length > 0
  ) {
    return { body: null, errors };
  }
  return {
    body: {
      name,
      check: {
        ...stored?.check,
        method: draft.method,
        url,
        headers,
        timeout_ms: timeoutMs,
        ...expectations.check,
        follow_redirects: draft.followRedirects,
        max_latency_ms: maxLatencyMs,
      },
      interval_s: draft.interval,
      threshold,
    },
    errors: null,
  };
}

/**
 * Builds the change that turns a stored monitor into the checked one, naming
 * only the fields that differ and the version they were based on.
 *
 * @param body - The monitor as the form has it.
 * @param stored - The monitor as it was read.
 * @returns The change, or null when nothing differs.
 */
export function changeFrom(
  body: MonitorCreate,
  stored: Monitor
): MonitorUpdate | null {
  const changes: Omit<MonitorUpdate, 'version'> = {
    ...(body.name === stored.name ? {} : { name: body.name }),
    ...(JSON.stringify(body.check) === JSON.stringify(stored.check)
      ? {}
      : { check: body.check }),
    ...(body.interval_s === stored.interval_s
      ? {}
      : { interval_s: body.interval_s }),
    ...(body.threshold === stored.threshold
      ? {}
      : { threshold: body.threshold }),
  };
  return Object.keys(changes).length === 0
    ? null
    : { version: stored.version, ...changes };
}
