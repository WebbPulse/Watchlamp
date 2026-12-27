import { describe, expect, it } from 'vitest';

import fontsCss from './fonts.css?raw';
import themeCss from './theme.css?raw';

/** A theme's tokens, by name without the leading dashes. */
type Tokens = ReadonlyMap<string, string>;

/**
 * Reads the declarations of the first rule that starts with a selector.
 *
 * @param selector - The text the rule starts with.
 * @returns Every `--wl-*` token the rule sets.
 * @throws Error When the stylesheet has no such rule.
 */
function readTokens(selector: string): Tokens {
  const start = themeCss.indexOf(selector);
  if (start === -1) {
    throw new Error(`theme.css has no rule for ${selector}.`);
  }
  const block = themeCss.slice(start, themeCss.indexOf('}', start));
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
 * Resolves a colour token through the tokens it points at.
 *
 * @param tokens - The theme.
 * @param name - The token.
 * @returns The colour as `#rrggbb`.
 * @throws Error When the token is missing or is not a hex colour.
 */
function colour(tokens: Tokens, name: string): string {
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
function contrast(tokens: Tokens, a: string, b: string): number {
  const first = luminance(colour(tokens, a));
  const second = luminance(colour(tokens, b));
  return (Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05);
}

const light = readTokens(':root,');
const darkRule = readTokens("[data-theme='dark'] {");
const dark: Tokens = new Map([...light, ...darkRule]);

/** The brand's colours: token, light value and dark value. */
const COLOURS: readonly (readonly [string, string, string])[] = [
  ['wl-bg', '#fbf6ee', '#170f25'],
  ['wl-surface', '#ffffff', '#21172f'],
  ['wl-sunk', '#f3ecdf', '#120b1d'],
  ['wl-ink', '#24173a', '#f6f0e6'],
  ['wl-muted', '#5d5270', '#baafcb'],
  ['wl-line', '#e2d9c9', '#3a2d52'],
  ['wl-primary', '#3d2466', '#c9b8ff'],
  ['wl-on-primary', '#ffffff', '#1a1030'],
  ['wl-link', '#5b3a9a', '#d6c9ff'],
  ['wl-lamp', '#c9b8ff', '#c9b8ff'],
  ['wl-mark-window', '#3d2466', '#c9b8ff'],
  ['wl-mark-lamp', '#c9b8ff', '#3d2466'],
  ['wl-state-up', '#12703a', '#55db8c'],
  ['wl-state-up-soft', '#e1f3e6', '#14321f'],
  ['wl-state-down', '#c21d3a', '#ff7a90'],
  ['wl-state-down-soft', '#fbe3e8', '#3d1624'],
  ['wl-state-degraded', '#b04a06', '#ffb35c'],
  ['wl-state-degraded-soft', '#fcebdc', '#3a2614'],
  ['wl-state-unknown', '#665f73', '#a59eb2'],
  ['wl-state-unknown-soft', '#eeeaf2', '#2a2238'],
  ['wl-state-paused', '#5d5270', '#baafcb'],
  ['wl-state-paused-soft', '#f3ecdf', '#120b1d'],
];

/** The ratios the brand spec lists: text, background, light and dark. */
const SPEC_RATIOS: readonly (readonly [string, string, number, number])[] = [
  ['wl-ink', 'wl-bg', 15.51, 16.37],
  ['wl-ink', 'wl-surface', 16.68, 15.08],
  ['wl-muted', 'wl-bg', 6.72, 8.91],
  ['wl-muted', 'wl-surface', 7.23, 8.21],
  ['wl-muted', 'wl-sunk', 6.15, 9.24],
  ['wl-on-primary', 'wl-primary', 12.78, 10.15],
  ['wl-link', 'wl-surface', 8.34, 11.12],
  ['wl-state-up', 'wl-state-up-soft', 5.34, 7.9],
  ['wl-state-down', 'wl-state-down-soft', 4.89, 6.3],
  ['wl-state-degraded', 'wl-state-degraded-soft', 4.72, 8.08],
  ['wl-state-unknown', 'wl-state-unknown-soft', 5.13, 5.88],
];

/** Every other text and background pair the dashboard draws. */
const TEXT_PAIRS: readonly (readonly [string, string])[] = [
  ['wl-ink', 'wl-sunk'],
  ['wl-ink', 'wl-line'],
  ['wl-on-primary', 'wl-link'],
  ['wl-surface', 'wl-state-down'],
  ['wl-state-paused', 'wl-state-paused-soft'],
  ['wl-night-ink', 'wl-night'],
];

/** Edges, focus rings and marks that must stand out from what they sit on. */
const GRAPHIC_PAIRS: readonly (readonly [string, string])[] = [
  ['wl-edge', 'wl-bg'],
  ['wl-edge', 'wl-surface'],
  ['wl-focus', 'wl-bg'],
  ['wl-focus', 'wl-surface'],
  ['wl-focus', 'wl-sunk'],
  ['wl-primary', 'wl-sunk'],
  ['wl-state-down', 'wl-sunk'],
  ['wl-state-down', 'wl-surface'],
  ['wl-mark-window', 'wl-bg'],
  ['wl-mark-window', 'wl-surface'],
];

describe.each([
  { name: 'light', tokens: light, column: 0 },
  { name: 'dark', tokens: dark, column: 1 },
] as const)('the $name theme', ({ tokens, column }) => {
  it.each(COLOURS)('sets %s to the brand value', (token, ...values) => {
    expect(colour(tokens, token)).toBe(values[column]);
  });

  it.each(SPEC_RATIOS)(
    'draws %s on %s at the contrast the spec lists',
    (text, background, ...ratios) => {
      const ratio = contrast(tokens, text, background);
      expect(ratio).toBeCloseTo(ratios[column], 1);
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    }
  );

  it.each(TEXT_PAIRS)('draws %s on %s at WCAG AA', (text, background) => {
    expect(contrast(tokens, text, background)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(GRAPHIC_PAIRS)('draws %s on %s at 3:1', (graphic, background) => {
    expect(contrast(tokens, graphic, background)).toBeGreaterThanOrEqual(3);
  });
});

describe('the stylesheets', () => {
  it('paints the same dark theme before the theme store has run', () => {
    expect(themeCss).toContain('@media (prefers-color-scheme: dark)');
    expect(readTokens(':root:not([data-theme]) {')).toEqual(darkRule);
  });

  it('serves every font from the dashboard itself', () => {
    const sources = [...fontsCss.matchAll(/url\('([^']+)'\)/g)].map(
      ([, source]) => source
    );
    expect(sources).toHaveLength(5);
    for (const source of sources) {
      expect(source).toMatch(/^\.\/fonts\/[\w-]+\.woff2$/);
    }
  });

  it.each(['Bricolage Grotesque', 'Atkinson Hyperlegible', 'DM Mono'])(
    'declares %s and uses it',
    (family) => {
      expect(fontsCss).toContain(`font-family: '${family}'`);
      expect(themeCss).toContain(`'${family}'`);
    }
  );
});
