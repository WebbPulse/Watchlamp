const ENTITIES: ReadonlyMap<string, string> = new Map([
  ['amp', '&'],
  ['lt', '<'],
  ['gt', '>'],
  ['quot', '"'],
  ['apos', "'"],
  ['#39', "'"],
  ['#x27', "'"],
  ['#x2F', '/'],
  ['#x2f', '/'],
]);
const ENTITY = /&(#x[0-9a-fA-F]+|#[0-9]+|[a-z]+);/g;
const SAFE_PROTOCOLS: ReadonlySet<string> = new Set([
  'http:',
  'https:',
  'mailto:',
]);

/**
 * Decodes the HTML entities the backend's sanitizer produces, so escaped markup shows as text.
 *
 * @param text - Sanitized Markdown.
 * @returns The text with known entities decoded; unknown ones are left as written.
 */
export function decodeEntities(text: string): string {
  return text.replace(
    ENTITY,
    (match, name: string) => ENTITIES.get(name) ?? match
  );
}

/**
 * Returns a link target only when it is an absolute http, https or mailto URL.
 *
 * @param target - The target as written in the Markdown.
 * @returns The target, or null when it must not become a link.
 */
export function safeHref(target: string): string | null {
  try {
    return SAFE_PROTOCOLS.has(new URL(target).protocol) ? target : null;
  } catch {
    return null;
  }
}
