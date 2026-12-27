import type { ReactNode } from 'react';

/** The states Watchlamp draws, each with a shape of its own. */
export type StatusShape =
  'up' | 'down' | 'degraded' | 'unknown' | 'paused' | 'maintenance';

/** Props for {@link StatusGlyph}. */
export interface StatusGlyphProps {
  /** The state to draw. */
  readonly status: StatusShape;
  /** The glyph's edge length in pixels. Defaults to 12. */
  readonly size?: number;
}

/** Each state's shape, on a 12 by 12 box in the current colour. */
const SHAPES: Readonly<Record<StatusShape, ReactNode>> = {
  up: <circle cx="6" cy="6" r="5" fill="currentColor" />,
  down: <path d="M1 2 H11 L6 11 Z" fill="currentColor" />,
  degraded: (
    <>
      <circle
        cx="6"
        cy="6"
        r="4.4"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
      />
      <path d="M6 1.6 A4.4 4.4 0 0 1 6 10.4 Z" fill="currentColor" />
    </>
  ),
  unknown: (
    <circle
      cx="6"
      cy="6"
      r="4.4"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeDasharray="2.2 1.8"
    />
  ),
  paused: (
    <path
      d="M3.5 2 V10 M8.5 2 V10"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
    />
  ),
  maintenance: <path d="M6 0.6 L11.4 6 L6 11.4 L0.6 6 Z" fill="currentColor" />,
};

/**
 * A state's shape: a filled circle for up, a triangle for down, a half circle
 * for degraded, a dashed ring for unknown, two bars for paused and a diamond
 * for maintenance. No two states share a shape, so state never depends on hue
 * alone. It is hidden from assistive technology: the word beside it names the
 * state.
 *
 * @param props - The state and the glyph's size.
 * @returns The glyph as an inline SVG.
 */
export function StatusGlyph({ status, size = 12 }: StatusGlyphProps) {
  return (
    <svg
      className="wl-state-glyph"
      data-glyph={status}
      width={size}
      height={size}
      viewBox="0 0 12 12"
      aria-hidden="true"
      focusable="false"
    >
      {SHAPES[status]}
    </svg>
  );
}
