import { useId } from 'react';

/** The torn upper edge of the hill behind the street. */
const HILL =
  'M-20 322 L2 315 L21 315 L41 306 L70 306 L86 296 L116 294 L135 290' +
  ' L158 298 L179 293 L198 293 L219 298 L248 296 L267 301 L284 299' +
  ' L308 294 L333 294 L353 291 L377 284 L393 283 L415 290 L437 292' +
  ' L466 288 L484 292 L504 298 L525 292 L556 289 L572 287 L592 282' +
  ' L613 282 L644 279 L660 276 L685 275 L702 281 L725 279 L754 285' +
  ' L767 281 L794 286 V600 H-20 Z';

/** The torn upper edge of the pavement in front of it. */
const PAVEMENT =
  'M-20 463 L-1 463 L28 463 L42 460 L69 459 L88 449 L115 446 L134 456' +
  ' L159 456 L174 461 L196 464 L226 461 L242 464 L270 467 L289 465' +
  ' L310 455 L328 455 L356 453 L372 451 L397 449 L415 449 L445 458' +
  ' L466 454 L484 457 L504 457 L528 453 L553 456 L577 452 L601 449' +
  ' L617 445 L637 445 L659 451 L688 444 L701 445 L726 454 L749 454' +
  ' L772 452 L794 456 V600 H-20 Z';

/** Stars, as x, y and radius. */
const STARS: readonly (readonly [number, number, number])[] = [
  [579, 21, 2.2],
  [183, 209, 2.2],
  [290, 175, 2.2],
  [516, 48, 1.2],
  [495, 103, 2.2],
  [503, 173, 1.6],
  [558, -96, 2.2],
  [39, 167, 2.2],
  [456, 148, 1.6],
  [546, 139, 2.2],
  [667, -97, 2.2],
  [726, 121, 1.6],
  [71, 120, 2.2],
];

/** One building cut from paper. */
interface Building {
  /** The class that sets the wall's paper. */
  readonly wall: string;
  /** The wall's outline. */
  readonly body: string;
  /** The class that sets the roof's paper. */
  readonly roof?: string;
  /** The roof's outline. */
  readonly top?: string;
}

/** The street's six buildings, left to right. */
const BUILDINGS: readonly Building[] = [
  { wall: 'wl-street-tone-1', body: 'M-110 212 H56 V560 H-110 Z' },
  {
    wall: 'wl-street-tone-3',
    body: 'M80 290 H232 V560 H80 Z',
    roof: 'wl-street-tone-2',
    top: 'M70 292 L155 236 L242 292 Z',
  },
  {
    wall: 'wl-street-house',
    body: 'M260 170 H500 V560 H260 Z',
    roof: 'wl-street-roof',
    top: 'M260 172 C260 110 500 110 500 172 Z',
  },
  { wall: 'wl-street-tone-1', body: 'M524 258 H640 V560 H524 Z' },
  {
    wall: 'wl-street-tone-2',
    body: 'M656 236 H800 V560 H656 Z',
    roof: 'wl-street-tone-3',
    top: 'M646 238 L728 182 L810 238 Z',
  },
  { wall: 'wl-street-tone-3', body: 'M824 270 H920 V560 H824 Z' },
];

/** The dark windows, as x and y of their top left corners. */
const DARK_WINDOWS: readonly (readonly [number, number])[] = [
  [-6, 250],
  [-6, 320],
  [104, 326],
  [170, 326],
  [104, 392],
  [170, 392],
  [286, 200],
  [442, 200],
  [286, 300],
  [442, 300],
  [286, 384],
  [442, 384],
  [548, 292],
  [592, 292],
  [548, 360],
  [592, 360],
  [682, 274],
  [682, 344],
  [738, 274],
  [738, 344],
];

/** The lit window's arch. */
const LIT_WINDOW =
  'M340 400 V318 C340 290 360 270 380 270 C400 270 420 290 420 318 V400 Z';

/** The lamp standing in it. */
const LAMP = 'M366 356 C366 338 372 330 380 330 C388 330 394 338 394 356 Z';

/**
 * The cut-paper night street: stars, a crescent moon, a torn hill and six plum
 * buildings with one lit window. It is decoration, drawn without filters or
 * motion, and hidden from assistive technology.
 *
 * @returns The scene as an inline SVG that covers its positioned parent.
 */
export function StreetScene() {
  const glowId = useId();
  return (
    <svg
      className="wl-street"
      viewBox="0 -140 760 700"
      preserveAspectRatio="xMidYMax slice"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <radialGradient id={glowId}>
          <stop offset="0" className="wl-street-glow" stopOpacity={0.55} />
          <stop offset="1" className="wl-street-glow" stopOpacity={0} />
        </radialGradient>
      </defs>
      <g className="wl-street-paper">
        {STARS.map(([cx, cy, r]) => (
          <circle
            key={`${cx.toString()},${cy.toString()}`}
            cx={cx}
            cy={cy}
            r={r}
          />
        ))}
        <circle cx="610" cy="110" r="40" />
      </g>
      <circle cx="627" cy="98" r="37" className="wl-street-sky" />
      <path d={HILL} transform="translate(0 -6)" className="wl-street-shadow" />
      <path d={HILL} className="wl-street-hill" />
      {BUILDINGS.map(({ wall, body, roof, top }) => (
        <g key={body}>
          <path
            d={top === undefined ? body : `${body} ${top}`}
            transform="translate(7 5)"
            className="wl-street-shadow"
          />
          <path d={body} className={wall} />
          {top === undefined ? null : <path d={top} className={roof} />}
        </g>
      ))}
      <g className="wl-street-window">
        {DARK_WINDOWS.map(([x, y]) => (
          <rect
            key={`${x.toString()},${y.toString()}`}
            x={x}
            y={y}
            width="28"
            height="38"
            rx="3"
          />
        ))}
      </g>
      <circle cx="380" cy="330" r="150" fill={`url(#${glowId})`} />
      <path d={LIT_WINDOW} className="wl-street-lit" />
      <path d={LAMP} className="wl-street-lamp" />
      <path d="M380 356 V370 M366 372 H394" className="wl-street-lamp-line" />
      <path
        d={PAVEMENT}
        transform="translate(0 -6)"
        className="wl-street-shadow"
      />
      <path d={PAVEMENT} className="wl-street-sky" />
    </svg>
  );
}
