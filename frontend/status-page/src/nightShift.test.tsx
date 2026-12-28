import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { afterEach, describe, expect, it } from 'vitest';
import { contrast, readThemes } from '../../brand/contrast';
import themeCss from '../../brand/theme.css?raw';
import type { StatusShape } from '../../brand/StatusGlyph';
import { App } from './App';
import { statusFixture } from './fixtures';
import type { BarStatus, ComponentStatus, StatusDocument } from './status';
import statusCss from './status.css?raw';
import { StatusView } from './StatusView';

/** Every text and background pair the status page draws. */
const TEXT_PAIRS: readonly (readonly [string, string])[] = [
  ['wl-ink', 'wl-bg'],
  ['wl-ink', 'wl-surface'],
  ['wl-ink', 'wl-sunk'],
  ['wl-muted', 'wl-bg'],
  ['wl-muted', 'wl-surface'],
  ['wl-link', 'wl-bg'],
  ['wl-link', 'wl-surface'],
  ['wl-state-up', 'wl-state-up-soft'],
  ['wl-state-degraded', 'wl-state-degraded-soft'],
  ['wl-state-down', 'wl-state-down-soft'],
  ['wl-state-maintenance', 'wl-state-maintenance-soft'],
  ['wl-state-unknown', 'wl-state-unknown-soft'],
];

/** Uptime bars, glyphs, edges and focus rings, and what they sit on. */
const GRAPHIC_PAIRS: readonly (readonly [string, string])[] = [
  ['wl-state-up', 'wl-surface'],
  ['wl-state-degraded', 'wl-surface'],
  ['wl-state-down', 'wl-surface'],
  ['wl-state-unknown', 'wl-surface'],
  ['wl-edge', 'wl-surface'],
  ['wl-focus', 'wl-bg'],
  ['wl-focus', 'wl-surface'],
];

/** Each component status with the shape that draws it. */
const COMPONENT_SHAPES: readonly (readonly [ComponentStatus, StatusShape])[] = [
  ['operational', 'up'],
  ['degraded', 'degraded'],
  ['outage', 'down'],
  ['maintenance', 'maintenance'],
  ['unknown', 'unknown'],
];

/** Each day status with the shape that draws it. */
const DAY_SHAPES: readonly (readonly [BarStatus, StatusShape])[] = [
  ['operational', 'up'],
  ['degraded', 'degraded'],
  ['outage', 'down'],
  ['no_data', 'unknown'],
];

/**
 * The fixture with one component, one day and the page all in a given state.
 *
 * @param status - The page's and the component's status.
 * @param day - The day's status.
 * @returns The document.
 */
function documentIn(
  status: ComponentStatus,
  day: BarStatus = 'operational'
): StatusDocument {
  return {
    ...statusFixture(),
    status,
    components: [
      {
        id: 'one',
        name: 'One',
        group: null,
        status,
        uptime_90d: null,
        bars: [{ day: '2026-12-09', uptime: null, status: day }],
      },
    ],
  };
}

/**
 * The shape drawn inside an element.
 *
 * @param element - The element.
 * @returns The glyph's shape, or null when there is none.
 */
function glyphIn(element: HTMLElement): string | null {
  return (
    element.querySelector('[data-glyph]')?.getAttribute('data-glyph') ?? null
  );
}

afterEach(() => {
  cleanup();
  clearPolledQueryCache();
  document.documentElement.removeAttribute('data-theme');
});

const { light, dark } = readThemes(themeCss);

describe.each([
  { name: 'light', tokens: light },
  { name: 'dark', tokens: dark },
])('the $name theme', ({ tokens }) => {
  it.each(TEXT_PAIRS)('draws %s on %s at WCAG AA', (text, background) => {
    expect(contrast(tokens, text, background)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(GRAPHIC_PAIRS)('draws %s on %s at 3:1', (graphic, background) => {
    expect(contrast(tokens, graphic, background)).toBeGreaterThanOrEqual(3);
  });
});

describe('the stylesheet', () => {
  it('takes every colour from the shared tokens', () => {
    expect(statusCss).toContain('var(--wl-bg)');
    expect(statusCss).not.toMatch(/#[\da-f]{3,8}\b|rgba?\(|light-dark\(/i);
  });
});

describe('status shapes', () => {
  it.each(COMPONENT_SHAPES)('draws %s as the %s shape', (status, shape) => {
    render(<StatusView document={documentIn(status)} />);

    expect(glyphIn(screen.getByTestId('overall-status'))).toBe(shape);
    expect(glyphIn(screen.getByTestId('component-one'))).toBe(shape);
  });

  it.each(DAY_SHAPES)('draws a day that was %s as %s', (status, shape) => {
    render(<StatusView document={documentIn('operational', status)} />);

    fireEvent.click(screen.getByRole('button'));

    expect(glyphIn(screen.getByTestId('day-detail-one'))).toBe(shape);
  });
});

describe('the page theme', () => {
  it.each([
    ['light', 'light'],
    ['dark', 'dark'],
    ['auto', null],
  ] as const)('paints a %s page on the whole document', async (mode, theme) => {
    document.documentElement.setAttribute('data-theme', 'unpainted');
    const shown = statusFixture();
    shown.page.theme.mode = mode;

    render(<App load={() => Promise.resolve(shown)} />);
    await screen.findByTestId('overall-status');

    await waitFor(() => {
      expect(document.documentElement.getAttribute('data-theme')).toBe(theme);
    });
  });

  it("keeps the tenant's accent colour", () => {
    const shown = statusFixture();
    shown.page.theme.accent_color = '#ff00aa';

    const { container } = render(<StatusView document={shown} />);

    expect(
      container
        .querySelector<HTMLElement>('.status-page')
        ?.style.getPropertyValue('--accent')
    ).toBe('#ff00aa');
    expect(statusCss).toContain('solid var(--accent)');
  });
});
