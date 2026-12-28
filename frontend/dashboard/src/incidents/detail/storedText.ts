/** Reads the update text the API stores. */

/** The entities the API's sanitizer writes, and what each stands for. */
const ENTITIES: ReadonlyMap<string, string> = new Map([
  ['&amp;', '&'],
  ['&lt;', '<'],
  ['&gt;', '>'],
  ['&quot;', '"'],
  ['&#x27;', "'"],
]);

/**
 * Undoes the one round of entity escaping the API applies when it stores an
 * update. The result is untrusted text: show it in a text node, never as HTML.
 *
 * @param stored - The stored text.
 * @returns The text as its author wrote it.
 */
export function textAsWritten(stored: string): string {
  return stored.replace(
    /&(?:amp|lt|gt|quot|#x27);/g,
    (entity) => ENTITIES.get(entity) ?? entity
  );
}
