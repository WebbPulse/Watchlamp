/**
 * Reads the colours out of `theme.css` and measures their contrast, so each
 * app's tests can hold the pairs it draws to WCAG.
 */

/** A theme's tokens, by name without the leading dashes. */
export type Tokens = ReadonlyMap<string, string>;

/** The tokens each theme paints. */
export interface Themes {
  /** The light theme. */
  readonly light: Tokens;
  /** The dark theme: the light one with the dark rule's tokens over it. */
  readonly dark: Tokens;
}

/**
 * Reads the declarations of the first rule that starts with a selector.
 *
 * @param css - The stylesheet.
 * @param selector - The text the rule starts with.
 * @returns Every `--wl-*` token the rule sets.
 * @throws Error When the stylesheet has no such rule.
 */
export function readTokens(css: string, selector: string): Tokens {
  const start = css.indexOf(selector);
  if (start === -1) {
    throw new Error(`theme.css has no rule for ${selector}.`);
  }
  const block = css.slice(start, css.indexOf('}', start));
  const tokens = new Map<string, string>();
  for (const match of block.matchAll(/--(wl-[\w-]+):\s*([^;]+);/g)) {
    const [, name, value] = match;
    if (name !== undefined && value !== undefined) {
      tokens.set(name, value.replace(/\s+/g, ' ').trim());
    }
  }
  return tokens;
}

/**
 * Reads both themes out of the stylesheet.
 *
 * @param css - The text of `theme.css`.
 * @returns The light and dark tokens.
 */
export function readThemes(css: string): Themes {
  const light = readTokens(css, ':root,');
  const dark = readTokens(css, "[data-theme='dark'] {");
  return { light, dark: new Map([...light, ...dark]) };
}

/**
 * Resolves a colour token through the tokens it points at.
 *
 * @param tokens - The theme.
 * @param name - The token.
 * @returns The colour as `#rrggbb`.
 * @throws Error When the token is missing or is not a hex colour.
 */
export function colour(tokens: Tokens, name: string): string {
  const value = tokens.get(name) ?? '';
  const alias = /^var\(--([\w-]+)\)$/.exec(value)?.[1];
  if (alias !== undefined) {
    return colour(tokens, alias);
  }
  if (!/^#[\da-f]{6}$/.test(value)) {
    throw new Error(`--${name} is not a colour: "${value}".`);
  }
  return value;
}

/**
 * The WCAG relative luminance of a colour.
 *
 * @param hex - The colour as `#rrggbb`.
 * @returns Its luminance from 0 to 1.
 */
function luminance(hex: string): number {
  const linear = (start: number): number => {
    const v = Number.parseInt(hex.slice(start, start + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * linear(1) + 0.7152 * linear(3) + 0.0722 * linear(5);
}

/**
 * The WCAG contrast ratio between two of a theme's colours.
 *
 * @param tokens - The theme.
 * @param a - One colour token.
 * @param b - The other.
 * @returns The ratio, from 1 to 21.
 */
export function contrast(tokens: Tokens, a: string, b: string): number {
  const first = luminance(colour(tokens, a));
  const second = luminance(colour(tokens, b));
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
}
