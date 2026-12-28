/** What the monitor form holds, checks and sends about what counts as up. */

import { z } from 'zod';

import type {
  Assertion,
  CheckConfig,
  HttpMethod,
  StatusRange,
} from '../../api/schemas';

/** The kinds of body check the form offers. */
export const BODY_CHECKS = [
  'none',
  'contains',
  'not_contains',
  'json_exists',
  'json_equals',
] as const;

/** Validates a kind of body check. */
export const bodyCheckSchema = z.enum(BODY_CHECKS);

/** One kind of body check. */
export type BodyCheck = z.infer<typeof bodyCheckSchema>;

/** The values of the inputs that say what counts as up. */
export interface ExpectationDraft {
  /** The accepted codes and ranges, separated by commas. */
  readonly expectedStatus: string;
  /** What is checked about the body. */
  readonly bodyCheck: BodyCheck;
  /** The text to look for, for a text check. */
  readonly keyword: string;
  /** The path to look up, for a JSON check. */
  readonly jsonPath: string;
  /** The value expected at the path, as JSON or as plain text. */
  readonly jsonEquals: string;
}

/** The message under each input that needs fixing. */
export type ExpectationErrors = Partial<Record<keyof ExpectationDraft, string>>;

/** The part of a check these inputs decide. */
export type Expectations = Pick<CheckConfig, 'expected_status' | 'assertion'>;

/** The inputs before anything is typed, holding the API's own defaults. */
export const EMPTY_EXPECTATIONS: ExpectationDraft = {
  expectedStatus: '200-399',
  bodyCheck: 'none',
  keyword: '',
  jsonPath: '',
  jsonEquals: '',
};

/** The paths the API supports: `$` followed by `.name` and `[index]` steps. */
const JSON_PATH = /^\$(?:\.[A-Za-z_][A-Za-z0-9_-]*|\[\d+\])*$/;

/** One accepted code, or an inclusive range of them. */
const STATUS_ENTRY = /^([1-5]\d\d)(?:\s*[-–]\s*([1-5]\d\d))?$/;

/** A JSON value. */
type JsonValue = z.infer<ReturnType<typeof z.json>>;

/**
 * Reads text as JSON.
 *
 * @param text - The text.
 * @returns The parsed value, or undefined when it is not JSON.
 */
function parseJson(text: string): JsonValue | undefined {
  try {
    return z.json().parse(JSON.parse(text));
  } catch {
    return undefined;
  }
}

/**
 * Writes an expected value for its input: text as it is, unless it would read
 * back as something else, and everything else as JSON.
 *
 * @param value - The value.
 * @returns The input's text.
 */
function formatExpectedValue(value: JsonValue): string {
  return typeof value === 'string' &&
    value !== '' &&
    value === value.trim() &&
    parseJson(value) === undefined
    ? value
    : JSON.stringify(value);
}

/**
 * Fills the inputs from a stored check.
 *
 * @param check - The check.
 * @returns The inputs' values.
 */
export function expectationsFrom(check: Expectations): ExpectationDraft {
  const { assertion } = check;
  const draft = {
    ...EMPTY_EXPECTATIONS,
    expectedStatus: check.expected_status
      .map((entry) =>
        typeof entry === 'number'
          ? String(entry)
          : `${String(entry.low)}-${String(entry.high)}`
      )
      .join(', '),
  };
  if (assertion === null) {
    return draft;
  }
  if (assertion.kind === 'keyword') {
    return {
      ...draft,
      bodyCheck: assertion.match,
      keyword: assertion.keyword,
    };
  }
  return assertion.equals === undefined
    ? { ...draft, bodyCheck: 'json_exists', jsonPath: assertion.path }
    : {
        ...draft,
        bodyCheck: 'json_equals',
        jsonPath: assertion.path,
        jsonEquals: formatExpectedValue(assertion.equals),
      };
}

/**
 * Reads the accepted status codes.
 *
 * @param value - What the input holds.
 * @returns The codes and ranges, or the message to show.
 */
function readExpectedStatus(
  value: string
): CheckConfig['expected_status'] | string {
  const entries: (number | StatusRange)[] = [];
  for (const part of value.split(',').map((text) => text.trim())) {
    const match = STATUS_ENTRY.exec(part);
    if (match === null) {
      return 'Enter codes from 100 to 599, such as 200-299, 404.';
    }
    const low = Number(match[1]);
    const high = match[2] === undefined ? null : Number(match[2]);
    if (high !== null && low > high) {
      return `Start the range ${part} with its lower code.`;
    }
    entries.push(high === null ? low : { low, high });
  }
  return entries;
}

/**
 * Whether JavaScript cannot hold a parsed number exactly, so sending it on
 * would change it. Looks inside lists and objects too.
 *
 * @param value - The parsed value.
 * @returns True when it is or holds a number past the exact integers.
 */
function isInexact(value: JsonValue): boolean {
  if (typeof value === 'object' && value !== null) {
    return Object.values(value).some(isInexact);
  }
  return typeof value === 'number' && Math.abs(value) > Number.MAX_SAFE_INTEGER;
}

/**
 * Reads the body check.
 *
 * @param draft - The inputs' values.
 * @returns The assertion, or null for none, and the messages to show.
 */
function readAssertion(draft: ExpectationDraft): {
  readonly assertion: Assertion | null;
  readonly errors: ExpectationErrors;
} {
  const { bodyCheck, keyword } = draft;
  if (bodyCheck === 'none') {
    return { assertion: null, errors: {} };
  }
  if (bodyCheck === 'contains' || bodyCheck === 'not_contains') {
    return {
      assertion: { kind: 'keyword', keyword, match: bodyCheck },
      errors: keyword === '' ? { keyword: 'Enter the text to look for.' } : {},
    };
  }
  const errors: ExpectationErrors = {};
  const path = draft.jsonPath.trim();
  if (!JSON_PATH.test(path)) {
    errors.jsonPath =
      'Start with $, then use .name and [0] steps, such as $.checks[0].status.';
  }
  if (bodyCheck === 'json_exists') {
    return { assertion: { kind: 'json_path', path }, errors };
  }
  const text = draft.jsonEquals.trim();
  const parsed = parseJson(text);
  const equals = parsed === undefined ? text : parsed;
  if (text === '') {
    errors.jsonEquals = 'Enter the expected value.';
  } else if (isInexact(equals)) {
    errors.jsonEquals = 'Use numbers up to 9,007,199,254,740,991.';
  }
  return { assertion: { kind: 'json_path', path, equals }, errors };
}

/**
 * Checks the inputs against the API's own limits. A body check on a HEAD
 * request is refused here, because its answer never has a body.
 *
 * @param draft - The inputs' values and the method they apply to.
 * @returns The part of the check to send, or the errors to show.
 */
export function checkExpectations(
  draft: ExpectationDraft & { readonly method: HttpMethod }
):
  | { readonly check: Expectations; readonly errors: null }
  | { readonly check: null; readonly errors: ExpectationErrors } {
  const status = readExpectedStatus(draft.expectedStatus);
  const { assertion, errors } = readAssertion(draft);
  if (assertion !== null && draft.method === 'HEAD') {
    errors.bodyCheck = 'A HEAD answer has no body. Use another method.';
  }
  if (typeof status === 'string') {
    return { check: null, errors: { ...errors, expectedStatus: status } };
  }
  return Object.keys(errors).length > 0
    ? { check: null, errors }
    : { check: { expected_status: status, assertion }, errors: null };
}
