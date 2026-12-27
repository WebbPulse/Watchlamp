/** What the maintenance form holds, checks and sends. */

import type {
  MaintenanceCreate,
  MaintenanceUpdate,
  MaintenanceWindow,
} from '../schemas';
import { resolveTime, toLocalInput, type TimeProblem } from './times';

/** The longest title the API takes. */
export const MAX_TITLE_LENGTH = 200;

/** The longest description the API takes. */
export const MAX_DESCRIPTION_LENGTH = 10_000;

/** The most components one window covers. */
export const MAX_COMPONENTS = 100;

/** The longest a window may run, in days. */
export const MAX_WINDOW_DAYS = 14;

const DAY_MS = 86_400_000;

/** The form's values as the inputs hold them. */
export interface MaintenanceDraft {
  /** The headline. */
  readonly title: string;
  /** The Markdown description. */
  readonly description: string;
  /** The start, as a `datetime-local` value. */
  readonly startsAt: string;
  /** The end, as a `datetime-local` value. */
  readonly endsAt: string;
  /** The IDs of the monitors it covers. */
  readonly components: readonly string[];
}

/** The message under each field that needs fixing. */
export type DraftErrors = Partial<Record<keyof MaintenanceDraft, string>>;

/** A checked draft: what to send, or what to fix. */
export type CheckedDraft =
  | { readonly body: MaintenanceCreate; readonly errors: null }
  | { readonly body: null; readonly errors: DraftErrors };

/** The form before anything is typed. */
export const EMPTY_DRAFT: MaintenanceDraft = {
  title: '',
  description: '',
  startsAt: '',
  endsAt: '',
  components: [],
};

/** The entities the API's sanitizer writes, and what each stands for. */
const ENTITIES: ReadonlyMap<string, string> = new Map([
  ['&amp;', '&'],
  ['&lt;', '<'],
  ['&gt;', '>'],
  ['&quot;', '"'],
  ['&#x27;', "'"],
]);

/**
 * Undoes the entity escaping the API applies when it stores a description, so
 * the author edits what they wrote and saving does not escape it twice. The
 * result is for a text input only: the API escapes it again on save.
 *
 * @param stored - The stored description.
 * @returns The Markdown as written.
 */
export function unescapeStored(stored: string): string {
  return stored.replace(
    /&(?:amp|lt|gt|quot|#x27);/g,
    (entity) => ENTITIES.get(entity) ?? entity
  );
}

/**
 * Fills the form from a stored window.
 *
 * @param window - The window.
 * @returns The draft.
 */
export function draftFrom(window: MaintenanceWindow): MaintenanceDraft {
  return {
    title: window.title,
    description: unescapeStored(window.description),
    startsAt: toLocalInput(window.starts_at),
    endsAt: toLocalInput(window.ends_at),
    components: window.components,
  };
}

/**
 * Words the problem with a time input.
 *
 * @param problem - The problem.
 * @param edge - Which end of the window the input sets.
 * @returns The message.
 */
function describeTimeProblem(
  problem: TimeProblem,
  edge: 'start' | 'end'
): string {
  return problem === 'missing'
    ? `Enter a date and time for the ${edge}.`
    : 'The clocks skip this time in your timezone. Pick another.';
}

/**
 * Checks a draft against the API's own limits.
 *
 * @param draft - The draft.
 * @param stored - The window being edited, or null for a new one.
 * @returns The whole window to send, or the errors to show.
 */
export function checkDraft(
  draft: MaintenanceDraft,
  stored: MaintenanceWindow | null
): CheckedDraft {
  const errors: DraftErrors = {};
  const title = draft.title.trim();
  const description = draft.description.trim();
  if (title === '') {
    errors.title = 'Enter a title.';
  } else if (title.length > MAX_TITLE_LENGTH) {
    errors.title = `Use at most ${MAX_TITLE_LENGTH} characters.`;
  }
  if (description.length > MAX_DESCRIPTION_LENGTH) {
    errors.description = `Use at most ${MAX_DESCRIPTION_LENGTH.toLocaleString('en')} characters.`;
  }
  if (draft.components.length === 0) {
    errors.components = 'Choose at least one component.';
  } else if (draft.components.length > MAX_COMPONENTS) {
    errors.components = `Choose at most ${MAX_COMPONENTS} components.`;
  }

  const start = resolveTime(draft.startsAt, stored?.starts_at ?? null);
  const end = resolveTime(draft.endsAt, stored?.ends_at ?? null);
  if (start.problem !== null) {
    errors.startsAt = describeTimeProblem(start.problem, 'start');
  }
  if (end.problem !== null) {
    errors.endsAt = describeTimeProblem(end.problem, 'end');
  }
  if (start.iso === null || end.iso === null) {
    return { body: null, errors };
  }
  const lengthMs = Date.parse(end.iso) - Date.parse(start.iso);
  if (lengthMs <= 0) {
    errors.endsAt = 'The end must be after the start.';
  } else if (lengthMs > MAX_WINDOW_DAYS * DAY_MS) {
    errors.endsAt = `A window can run for at most ${MAX_WINDOW_DAYS} days.`;
  }
  if (Object.keys(errors).length > 0) {
    return { body: null, errors };
  }
  return {
    body: {
      title,
      description,
      starts_at: start.iso,
      ends_at: end.iso,
      components: [...draft.components],
    },
    errors: null,
  };
}

/**
 * Whether two lists hold the same components, in any order.
 *
 * @param a - One list.
 * @param b - The other.
 * @returns True when they match.
 */
function sameComponents(a: readonly string[], b: readonly string[]): boolean {
  const held = new Set(a);
  return held.size === new Set(b).size && b.every((id) => held.has(id));
}

/**
 * Builds the change that turns a stored window into the checked one, naming
 * only the fields that differ and the version they were based on.
 *
 * @param body - The window as the form has it.
 * @param stored - The window as it was read.
 * @returns The change, or null when nothing differs.
 */
export function changeFrom(
  body: MaintenanceCreate,
  stored: MaintenanceWindow
): MaintenanceUpdate | null {
  const changes: Omit<MaintenanceUpdate, 'version'> = {
    ...(body.title === stored.title ? {} : { title: body.title }),
    ...(body.description === unescapeStored(stored.description).trim()
      ? {}
      : { description: body.description }),
    ...(body.starts_at === stored.starts_at
      ? {}
      : { starts_at: body.starts_at }),
    ...(body.ends_at === stored.ends_at ? {} : { ends_at: body.ends_at }),
    ...(sameComponents(body.components, stored.components)
      ? {}
      : { components: body.components }),
  };
  return Object.keys(changes).length === 0
    ? null
    : { version: stored.version, ...changes };
}
