import { describe, expect, it } from 'vitest';

import { colour, contrast, readThemes, readTokens } from '../../brand/contrast';
import fontsCss from '../../brand/fonts.css?raw';
import themeCss from '../../brand/theme.css?raw';

const { light, dark } = readThemes(themeCss);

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
  ['wl-state-maintenance', '#5b3a9a', '#d6c9ff'],
  ['wl-state-maintenance-soft', '#f3ecdf', '#120b1d'],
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
    expect(readTokens(themeCss, ':root:not([data-theme]) {')).toEqual(
      readTokens(themeCss, "[data-theme='dark'] {")
    );
  });

  it('serves every font from the app itself', () => {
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
