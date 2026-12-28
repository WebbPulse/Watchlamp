import { useId } from 'react';

/** Props for {@link ProductMark}. */
export interface ProductMarkProps {
  /** The mark's edge length in pixels. Defaults to 32. */
  readonly size?: number;
}

/** The hand-cut arch of the window. */
const ARCH =
  'M11.5 60 L11 27.5 C11.6 14.6 20.6 5.2 32.2 5 C43.8 5.3 52.6 14.8 53 27.8 L52.5 60.2 Z';

/** The domed lamp inside it. */
const DOME = 'M23 41 C22.6 31 27 24 32.3 23.8 C37.6 24 41.2 30.6 41.1 41.2 Z';

/**
 * The Watchlamp mark: an arched, hand-cut window with a lamp on its sill. The
 * theme's mark tokens pick its colourway. It is decorative: the wordmark
 * beside it carries the name.
 *
 * @param props - The mark's size.
 * @returns The mark as an inline SVG.
 */
export function ProductMark({ size = 32 }: ProductMarkProps) {
  const glowId = useId();
  return (
    <svg
      className="wl-mark"
      width={size}
      height={size}
      viewBox="0 0 64 64"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <radialGradient id={glowId}>
          <stop offset="0" className="wl-mark-glow" stopOpacity={0.9} />
          <stop offset="1" className="wl-mark-glow" stopOpacity={0} />
        </radialGradient>
      </defs>
      <path
        d={ARCH}
        transform="translate(2.2 2.2)"
        className="wl-mark-offset"
      />
      <path d={ARCH} className="wl-mark-window" />
      <circle cx="32" cy="33" r="17" fill={`url(#${glowId})`} />
      <path d={DOME} className="wl-mark-lamp" />
      <path d="M20 45.5 H44" className="wl-mark-sill" />
    </svg>
  );
}
