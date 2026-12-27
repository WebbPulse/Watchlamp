import { describe, expect, it } from 'vitest';

import themeCss from './theme.css?raw';

/** A colour as red, green and blue channels from 0 to 1. */
type Rgb = readonly [number, number, number];

/**
 * Reads every `--wl-*` colour a theme block sets.
 *
 * @param block - The CSS text of one theme block.
 * @returns The colours by token name, as their `hsl()` arguments.
 */
function colourTokens(block: string): Map<string, string> {
  const tokens = new Map<string, string>();
  for (const match of block.matchAll(/--(wl-[\w-]+):\s*hsl\(([^)]*)\)/g)) {
    const [, name, value] = match;
    if (name !== undefined && value !== undefined) {
      tokens.set(name, value);
    }
  }
  return tokens;
}

/**
 * Converts `hsl()` arguments such as `220 10% 38%` to RGB.
 *
 * @param hsl - The arguments.
 * @returns The colour's channels.
 */
function toRgb(hsl: string): Rgb {
  const [h = 0, s = 0, l = 0] = (hsl.split('/')[0] ?? '')
    .trim()
    .split(/\s+/)
    .map((part) => Number.parseFloat(part));
  const saturation = s / 100;
  const lightness = l / 100;
  const chroma = saturation * Math.min(lightness, 1 - lightness);
  const channel = (n: number): number => {
    const k = (n + h / 30) % 12;
    return lightness - chroma * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  };
  return [channel(0), channel(8), channel(4)];
}

/**
 * The WCAG relative luminance of a colour.
 *
 * @param rgb - The colour.
 * @returns Its luminance from 0 to 1.
 */
function luminance([r, g, b]: Rgb): number {
  const linear = (v: number): number =>
    v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
}

/**
 * The WCAG contrast ratio between two colours.
 *
 * @param a - One colour's `hsl()` arguments.
 * @param b - The other's.
 * @returns The ratio, from 1 to 21.
 */
function contrast(a: string, b: string): number {
  const [high, low] = [luminance(toRgb(a)), luminance(toRgb(b))].sort(
    (x, y) => y - x
  );
  return ((high ?? 0) + 0.05) / ((low ?? 0) + 0.05);
}

const [lightBlock = '', darkBlock = ''] = themeCss.split("[data-theme='dark']");
const light = colourTokens(lightBlock);
const dark = new Map([...light, ...colourTokens(darkBlock)]);

/** Text and background token pairs that must meet WCAG AA for body text. */
const TEXT_PAIRS: readonly (readonly [string, string])[] = [
  ...['up', 'down', 'degraded', 'paused', 'unknown'].map(
    (state) => [`wl-state-${state}`, `wl-state-${state}-soft`] as const
  ),
  ['wl-text', 'wl-surface'],
  ['wl-text-muted', 'wl-surface'],
  ['wl-text-faint', 'wl-surface'],
  ['wl-text-muted', 'wl-page'],
  ['wl-header-muted', 'wl-header-bg'],
  ['wl-header-text', 'wl-header-bg'],
  ['wl-header-text', 'wl-header-hover'],
  ['wl-text', 'wl-surface-sunken'],
  ['wl-signal-text', 'wl-signal'],
];

describe.each([
  ['light', light],
  ['dark', dark],
] as const)('the %s theme', (_name, tokens) => {
  it.each(TEXT_PAIRS)('draws %s on %s at WCAG AA', (text, background) => {
    const foreground = tokens.get(text);
    const ground = tokens.get(background);
    expect(foreground).toBeDefined();
    expect(ground).toBeDefined();
    expect(contrast(foreground ?? '', ground ?? '')).toBeGreaterThanOrEqual(
      4.5
    );
  });
});
