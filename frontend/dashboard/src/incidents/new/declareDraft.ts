/** What the declare form holds and checks. */

import type { IncidentCreate } from '../schemas';

/** The longest title the API takes. */
export const MAX_TITLE_LENGTH = 200;

/** The longest first update the API takes. */
export const MAX_BODY_LENGTH = 10_000;

/** The most components one incident names. */
export const MAX_COMPONENTS = 100;

/** The form's values. */
export interface DeclareDraft {
  /** The public headline. */
  readonly title: string;
  /** How bad it is. */
  readonly severity: IncidentCreate['severity'];
  /** How far along it is. */
  readonly status: IncidentCreate['status'];
  /** The first update, in Markdown. */
  readonly body: string;
  /** The IDs of the monitors it affects. */
  readonly components: readonly string[];
}

/** The message under each field that needs fixing. */
export type DeclareErrors = Partial<
  Record<'title' | 'body' | 'components', string>
>;

/** The form before anything is typed. */
export const EMPTY_DRAFT: DeclareDraft = {
  title: '',
  severity: 'error',
  status: 'investigating',
  body: '',
  components: [],
};

/**
 * Checks a draft.
 *
 * @param draft - The form's values.
 * @returns What to fix; empty when it can be sent.
 */
export function errorsIn(draft: DeclareDraft): DeclareErrors {
  return {
    ...(draft.title.trim() === '' ? { title: 'Enter a title.' } : {}),
    ...(draft.body.trim() === '' ? { body: 'Write the first update.' } : {}),
    ...(draft.components.length > MAX_COMPONENTS
      ? { components: `Choose at most ${String(MAX_COMPONENTS)} components.` }
      : {}),
  };
}

/**
 * Turns a checked draft into the request body.
 *
 * @param draft - The form's values.
 * @returns The body.
 */
export function bodyFrom(draft: DeclareDraft): IncidentCreate {
  return {
    title: draft.title.trim(),
    severity: draft.severity,
    status: draft.status,
    body: draft.body.trim(),
    components: [...draft.components],
  };
}
