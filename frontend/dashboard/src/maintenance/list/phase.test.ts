import { describe, expect, it } from 'vitest';

import { FIXTURE_WINDOW } from '../../fixtures/fixtureMaintenance';
import type { MaintenanceWindow } from '../schemas';
import { groupByPhase, phaseAt } from './phase';

/**
 * A window on one day.
 *
 * @param id - Its ID.
 * @param start - The UTC time it starts, as `HH:MM`.
 * @param end - The UTC time it ends, as `HH:MM`.
 * @returns The window.
 */
function windowOn(id: string, start: string, end: string): MaintenanceWindow {
  return {
    ...FIXTURE_WINDOW,
    maintenance_id: id,
    starts_at: `2027-01-05T${start}:00Z`,
    ends_at: `2027-01-05T${end}:00Z`,
  };
}

describe('phaseAt', () => {
  it.each([
    ['2027-01-05T09:59:59.999Z', 'scheduled'],
    ['2027-01-05T10:00:00.000Z', 'in_progress'],
    ['2027-01-05T10:59:59.999Z', 'in_progress'],
    ['2027-01-05T11:00:00.000Z', 'completed'],
  ] as const)('at %s is %s', (at, phase) => {
    expect(phaseAt(windowOn('w', '10:00', '11:00'), Date.parse(at))).toBe(
      phase
    );
  });
});

describe('groupByPhase', () => {
  const now = Date.parse('2027-01-05T12:00:00Z');

  it('orders the phases, and each phase by what is nearest', () => {
    const groups = groupByPhase(
      [
        windowOn('past-early', '01:00', '02:00'),
        windowOn('next-late', '20:00', '21:00'),
        windowOn('live-long', '11:00', '19:00'),
        windowOn('past-late', '08:00', '09:00'),
        windowOn('next-soon', '13:00', '22:00'),
        windowOn('live-short', '11:30', '12:30'),
      ],
      now
    );

    expect(
      groups.map(({ title, windows }) => [
        title,
        windows.map(({ maintenance_id }) => maintenance_id),
      ])
    ).toEqual([
      ['In progress', ['live-short', 'live-long']],
      ['Upcoming', ['next-soon', 'next-late']],
      ['Past', ['past-late', 'past-early']],
    ]);
  });

  it('leaves out a phase with no windows', () => {
    const groups = groupByPhase([windowOn('w', '13:00', '14:00')], now);

    expect(groups.map(({ phase }) => phase)).toEqual(['scheduled']);
  });
});
