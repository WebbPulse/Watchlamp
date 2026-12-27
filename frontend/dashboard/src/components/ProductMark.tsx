/** Props for {@link ProductMark}. */
export interface ProductMarkProps {
  /** The mark's edge length in pixels. Defaults to 28. */
  readonly size?: number;
}

/**
 * The Watchlamp lighthouse mark, the same drawing as the favicon. It is
 * decorative: the wordmark beside it carries the name.
 *
 * @param props - The mark's size.
 * @returns The mark as an inline SVG.
 */
export function ProductMark({ size = 28 }: ProductMarkProps) {
  return (
    <svg
      className="wl-mark"
      width={size}
      height={size}
      viewBox="0 0 64 64"
      aria-hidden="true"
      focusable="false"
    >
      <rect width="64" height="64" rx="14" className="wl-mark-ground" />
      <path d="M26 21L6 13v16z M38 21l20-8v16z" className="wl-mark-beam" />
      <g className="wl-mark-tower">
        <path d="M25 54l3-24h8l3 24z" />
        <path d="M18 54h28" />
        <path d="M26 16l6-5 6 5" />
      </g>
      <rect
        x="27"
        y="17"
        width="10"
        height="9"
        rx="2"
        className="wl-mark-lamp"
      />
    </svg>
  );
}
