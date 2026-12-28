import type { Monitor } from '../api/schemas';
import { StatusGlyph } from '../../../brand/StatusGlyph';
import {
  displayState,
  hasBeenChecked,
  NOT_CHECKED_YET,
  STATE_LABELS,
} from './display';

/** Props for {@link StateBadge}. */
export interface StateBadgeProps {
  /** The monitor whose state is drawn. */
  readonly monitor: Pick<Monitor, 'paused' | 'state' | 'last_checked_at'>;
}

/**
 * A monitor's current state as a shape and a word, coloured by the theme's
 * state tokens. A monitor never checked says so rather than naming a state.
 * The word and the shape carry the meaning; the colour only reinforces it.
 *
 * @param props - The monitor.
 * @returns The state badge.
 */
export function StateBadge({ monitor }: StateBadgeProps) {
  const state = displayState(monitor);
  return (
    <span className="wl-state" data-state={state}>
      <StatusGlyph status={state} />
      {state === 'unknown' && !hasBeenChecked(monitor)
        ? NOT_CHECKED_YET
        : STATE_LABELS[state]}
    </span>
  );
}
