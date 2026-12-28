/** What the monitor form holds, checks and sends about request headers. */

import type { TargetOrigin } from './target';

/**
 * What the API answers instead of a header's value, and what it takes back to
 * mean "keep the stored value".
 */
export const REDACTED = '********';

/** One header as the form holds it. */
export interface HeaderRow {
  /** Tells the rows apart while they are edited. */
  readonly id: number;
  /** The header's name. */
  readonly name: string;
  /** What was typed, or null for a stored value that is kept. */
  readonly value: string | null;
  /** Whether the API already holds a value under this name. */
  readonly isStored: boolean;
  /**
   * The origin the URL had when the value was last typed, or null when nothing
   * was typed or the URL could not be read.
   */
  readonly valueOrigin: string | null;
}

/** The message under each input of a row that needs fixing. */
export interface HeaderRowErrors {
  /** What is wrong with the name. */
  readonly name: string | undefined;
  /** What is wrong with the value. */
  readonly value: string | undefined;
}

/** The checked rows: what to send, or what to fix by row id. */
export type CheckedHeaders =
  | { readonly headers: Record<string, string>; readonly errors: null }
  | {
      readonly headers: null;
      readonly errors: ReadonlyMap<number, HeaderRowErrors>;
    };

/** The characters HTTP allows in a header name. */
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;

/** The characters a check can send in a value: printable ASCII and tabs. */
const HEADER_VALUE = /^[\t\x20-\x7e]+$/;

/**
 * Lists a stored check's headers by name, each keeping its value. Whatever
 * the API answered as the value is dropped here.
 *
 * @param headers - The headers as they were read.
 * @returns The rows.
 */
export function headerRowsFrom(
  headers: Readonly<Record<string, string>>
): readonly HeaderRow[] {
  return Object.keys(headers).map((name, id) => ({
    id,
    name,
    value: null,
    isStored: true,
    valueOrigin: null,
  }));
}

/**
 * Adds an empty row.
 *
 * @param rows - The rows.
 * @returns The rows with the new one last.
 */
export function addHeaderRow(rows: readonly HeaderRow[]): readonly HeaderRow[] {
  const id = Math.max(-1, ...rows.map((row) => row.id)) + 1;
  return [
    ...rows,
    { id, name: '', value: '', isStored: false, valueOrigin: null },
  ];
}

/**
 * Reads a row for the URL the form holds. A stored header's replacement counts
 * only on the origin it was typed for, so a secret meant for one host is never
 * sent to another. Anywhere else it is as if nothing had been typed.
 *
 * @param row - The row.
 * @param origin - Where the URL in the form points.
 * @returns The row to show and send.
 */
export function rowAt(row: HeaderRow, origin: TargetOrigin): HeaderRow {
  return row.isStored && row.valueOrigin !== origin.current
    ? { ...row, value: null, valueOrigin: null }
    : row;
}

/**
 * Says what is wrong with a header's name.
 *
 * @param name - The trimmed name.
 * @param isRepeated - Whether an earlier row has it, in any letter case.
 * @returns The message, or undefined when it can be sent.
 */
function nameError(name: string, isRepeated: boolean): string | undefined {
  if (name === '') {
    return 'Enter a header name.';
  }
  if (!HEADER_NAME.test(name)) {
    return 'Use letters, digits and hyphens, without spaces.';
  }
  if (name.toLowerCase() === 'host') {
    return 'Host is set from the URL.';
  }
  return isRepeated ? 'This header is already listed.' : undefined;
}

/**
 * Says what is wrong with a typed value.
 *
 * @param value - The trimmed value.
 * @returns The message, or undefined when it can be sent.
 */
function valueError(value: string): string | undefined {
  if (value === '') {
    return 'Enter a value.';
  }
  if (value === REDACTED) {
    return 'Enter the real value, not the mask.';
  }
  return HEADER_VALUE.test(value)
    ? undefined
    : 'Use plain ASCII characters on one line.';
}

/**
 * Checks the rows and builds the headers to send. The API replaces the whole
 * set: a kept header goes back as the mask, which keeps its stored value, and
 * one left out is removed. On a new origin the API keeps no stored value, so
 * every stored header needs one typed for it.
 *
 * @param rows - The rows.
 * @param origin - Where the URL in the form points.
 * @returns The headers, or the messages to show.
 */
export function checkHeaders(
  rows: readonly HeaderRow[],
  origin: TargetOrigin
): CheckedHeaders {
  const errors = new Map<number, HeaderRowErrors>();
  const stored = rows.filter((row) => row.isStored);
  const seen = new Set(stored.map((row) => row.name.toLowerCase()));
  const headers: [string, string][] = [];
  for (const held of rows) {
    const row = rowAt(held, origin);
    const name = row.isStored ? row.name : row.name.trim();
    const value = row.value === null ? REDACTED : row.value.trim();
    const isMissing =
      row.isStored && origin.isNew && (row.value ?? '').trim() === '';
    const typedError = row.value === null ? undefined : valueError(value);
    const problems = {
      name: row.isStored
        ? undefined
        : nameError(name, seen.has(name.toLowerCase())),
      value: isMissing
        ? 'Enter a new value or remove this header.'
        : typedError,
    };
    if (problems.name !== undefined || problems.value !== undefined) {
      errors.set(row.id, problems);
    }
    seen.add(name.toLowerCase());
    headers.push([name, value]);
  }
  return errors.size > 0
    ? { headers: null, errors }
    : { headers: Object.fromEntries(headers), errors: null };
}
