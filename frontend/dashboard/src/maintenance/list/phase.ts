/**
 * Where a maintenance window stands against the clock, by the same rule as
 * `MaintenanceWindow.phase` in the backend, which the status page renders by.
 */

import type { MaintenanceWindow } from '../schemas';

/** Where a window stands, named as the API names it. */
export type MaintenancePhase = 'in_progress' | 'scheduled' | 'completed';

/** The windows of one phase, in the order they are listed. */
export interface PhaseGroup {
  /** The phase. */
  readonly phase: MaintenancePhase;
  /** The group's heading. */
  readonly title: string;
  /** Its windows. */
  readonly windows: readonly MaintenanceWindow[];
}

/** The part of a window its phase depends on. */
type WindowTimes = Pick<MaintenanceWindow, 'starts_at' | 'ends_at'>;

/** The phases in reading order, with their headings. */
const PHASES: readonly Pick<PhaseGroup, 'phase' | 'title'>[] = [
  { phase: 'in_progress', title: 'In progress' },
  { phase: 'scheduled', title: 'Upcoming' },
  { phase: 'completed', title: 'Past' },
];

/**
 * Places a window against a moment. The start belongs to the window and the
 * end does not.
 *
 * @param window - The window.
 * @param now - The moment, in epoch milliseconds.
 * @returns The phase.
 */
export function phaseAt(window: WindowTimes, now: number): MaintenancePhase {
  if (now < Date.parse(window.starts_at)) {
    return 'scheduled';
  }
  return now < Date.parse(window.ends_at) ? 'in_progress' : 'completed';
}

/**
 * Orders two windows of one phase: the next to end or start first, and the
 * most recently ended first.
 *
 * @param phase - The phase both are in.
 * @param a - One window.
 * @param b - The other.
 * @returns Negative when `a` comes first.
 */
function compareIn(phase: MaintenancePhase, a: WindowTimes, b: WindowTimes) {
  if (phase === 'scheduled') {
    return Date.parse(a.starts_at) - Date.parse(b.starts_at);
  }
  const byEnd = Date.parse(a.ends_at) - Date.parse(b.ends_at);
  return phase === 'in_progress' ? byEnd : -byEnd;
}

/**
 * Groups windows by phase, leaving out the phases with none.
 *
 * @param windows - The windows.
 * @param now - The moment to group them at, in epoch milliseconds.
 * @returns The groups: in progress, upcoming, then past.
 */
export function groupByPhase(
  windows: readonly MaintenanceWindow[],
  now: number
): readonly PhaseGroup[] {
  return PHASES.map(({ phase, title }) => ({
    phase,
    title,
    windows: windows
      .filter((window) => phaseAt(window, now) === phase)
      .sort((a, b) => compareIn(phase, a, b)),
  })).filter((group) => group.windows.length > 0);
}
