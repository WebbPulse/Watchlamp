import {
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react';

import type { DailyUptime } from '../checks/schemas';
import { formatDay } from './uptime';

/** Props for {@link DayScrubber}. */
export interface DayScrubberProps {
  /** What the control reads out, such as `Uptime by day`. */
  readonly label: string;
  /** The days drawn, oldest first, each as wide as the next. */
  readonly days: readonly DailyUptime[];
  /** Words a day's figures, one per line. */
  readonly describe: (day: DailyUptime) => readonly string[];
  /** Draws the chart, given the day being read or null. */
  readonly children: (active: number | null) => ReactNode;
}

/**
 * Finds the day a key moves to.
 *
 * @param key - The key pressed.
 * @param current - The day being read.
 * @param last - The last day.
 * @returns The day to read, or null when the key moves nowhere.
 */
function dayForKey(key: string, current: number, last: number): number | null {
  switch (key) {
    case 'ArrowLeft':
    case 'ArrowDown':
      return Math.max(0, current - 1);
    case 'ArrowRight':
    case 'ArrowUp':
      return Math.min(last, current + 1);
    case 'Home':
      return 0;
    case 'End':
      return last;
    default:
      return null;
  }
}

/**
 * Reads a daily chart one day at a time. The day under the pointer shows in a
 * bubble; with keyboard focus the arrow keys, Home and End move between days,
 * and assistive technology hears each day's figures.
 *
 * @param props - The label, the days, their wording and the chart.
 * @returns The chart with its reading layer.
 */
export function DayScrubber({
  label,
  days,
  describe,
  children,
}: DayScrubberProps) {
  const [picked, setPicked] = useState<number | null>(null);
  const last = days.length - 1;
  const active = picked === null ? null : Math.min(picked, last);
  const day = days[active ?? last];
  if (day === undefined) {
    return null;
  }
  const lines = describe(day);

  const pickUnder = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const share = box.width === 0 ? 1 : (event.clientX - box.left) / box.width;
    setPicked(Math.max(0, Math.min(last, Math.floor(share * days.length))));
  };
  const pickByKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const next = dayForKey(event.key, active ?? last, last);
    if (next !== null) {
      event.preventDefault();
      setPicked(next);
    }
  };
  const position = (((active ?? last) + 0.5) / days.length) * 100;

  return (
    <div
      className="wl-scrubber"
      role="slider"
      tabIndex={0}
      aria-label={label}
      aria-valuemin={1}
      aria-valuemax={days.length}
      aria-valuenow={(active ?? last) + 1}
      aria-valuetext={[formatDay(day), ...lines].join(', ')}
      onPointerDown={pickUnder}
      onPointerMove={pickUnder}
      onPointerLeave={() => {
        setPicked(null);
      }}
      onFocus={() => {
        setPicked((current) => current ?? last);
      }}
      onBlur={() => {
        setPicked(null);
      }}
      onKeyDown={pickByKey}
    >
      {children(active)}
      {active === null ? null : (
        <div
          className="wl-scrubber-bubble wl-num"
          data-testid="day-readout"
          style={{
            left: `${String(position)}%`,
            transform: `translateX(-${String(position)}%)`,
          }}
        >
          <strong>{formatDay(day)}</strong>
          {lines.map((line) => (
            <span key={line}>{line}</span>
          ))}
        </div>
      )}
    </div>
  );
}
