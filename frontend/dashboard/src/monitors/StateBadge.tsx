import type { Monitor } from '../api/schemas';
import { displayState, hasBeenChecked, STATE_LABELS } from './display';

/** Props for {@link StateBadge}. */
export interface StateBadgeProps {
  /** The monitor whose state is drawn. */
  readonly monitor: Pick<Monitor, 'paused' | 'state'>;
}

/**
 * A monitor's current state as a lamp and a word, coloured by the theme's
 * state tokens. A monitor never checked says so rather than naming a state.
 * The word carries the meaning; the colour only reinforces it.
 *
 * @param props - The monitor.
 * @returns The state badge.
 */
export function StateBadge({ monitor }: StateBadgeProps) {
  const state = displayState(monitor);
  return (
    <span className="wl-state" data-state={state}>
      <span className="wl-state-lamp" aria-hidden="true" />
      {state === 'unknown' && !hasBeenChecked(monitor)
        ? 'No checks yet'
        : STATE_LABELS[state]}
    </span>
  );
}
