import { describe, expect, it } from 'vitest';
import {
  MAX_RECENT_INCIDENTS,
  incidentCoverageStart,
  incidentsOnDay,
} from './dayDetail';
import { statusFixture } from './fixtures';
import type { Incident } from './status';

/**
 * Builds a resolved incident.
 *
 * @param id - Its id.
 * @param startedAt - When it started.
 * @param resolvedAt - When it was resolved.
 * @param components - The components it names.
 * @returns The incident.
 */
function resolved(
  id: string,
  startedAt: string,
  resolvedAt: string,
  components: string[] = []
): Incident {
  return {
    id,
    title: `Incident ${id}`,
    status: 'resolved',
    started_at: startedAt,
    resolved_at: resolvedAt,
    components,
    updates: [],
  };
}

/**
 * Reads the titles of a day's incidents, or the reason they are not listed.
 *
 * @param result - The day's incidents.
 * @returns The titles, or the first published day.
 */
function titles(result: ReturnType<typeof incidentsOnDay>): unknown {
  return result.kind === 'covered'
    ? result.incidents.map((incident) => incident.title)
    : { since: result.since };
}

describe('incidentsOnDay', () => {
  it('lists the open incident on the day it started, for its component only', () => {
    const document = statusFixture();

    expect(titles(incidentsOnDay(document, 'mon-api', '2026-12-09'))).toEqual([
      'Elevated API errors',
    ]);
    expect(titles(incidentsOnDay(document, 'mon-web', '2026-12-09'))).toEqual(
      []
    );
  });

  it('lists a resolved incident only on the days it overlapped', () => {
    const document = statusFixture();

    expect(titles(incidentsOnDay(document, 'mon-web', '2026-12-01'))).toEqual([
      'Website slow',
    ]);
    expect(titles(incidentsOnDay(document, 'mon-web', '2026-12-02'))).toEqual(
      []
    );
    expect(titles(incidentsOnDay(document, 'mon-web', '2026-11-30'))).toEqual(
      []
    );
  });

  it('keeps an open incident on every day since it started', () => {
    const document = statusFixture();
    const open = document.incidents.open[0];
    if (open === undefined) {
      throw new Error('The fixture has an open incident.');
    }
    open.started_at = '2026-12-07T23:30:00Z';

    for (const day of ['2026-12-07', '2026-12-08', '2026-12-09']) {
      expect(titles(incidentsOnDay(document, 'mon-api', day))).toEqual([
        'Elevated API errors',
      ]);
    }
    expect(titles(incidentsOnDay(document, 'mon-api', '2026-12-06'))).toEqual(
      []
    );
  });

  it('applies an incident naming no components to every component', () => {
    const document = statusFixture();
    document.incidents.recent = [
      resolved('org', '2026-12-05T01:00:00Z', '2026-12-05T02:00:00Z'),
    ];

    expect(titles(incidentsOnDay(document, 'mon-db', '2026-12-05'))).toEqual([
      'Incident org',
    ]);
  });

  it('lists an incident once even when it is both open and recent', () => {
    const document = statusFixture();
    const open = document.incidents.open[0];
    if (open === undefined) {
      throw new Error('The fixture has an open incident.');
    }
    document.incidents.recent.push(open);

    expect(titles(incidentsOnDay(document, 'mon-api', '2026-12-09'))).toEqual([
      'Elevated API errors',
    ]);
  });

  it('refuses to list incidents older than the published window', () => {
    const document = statusFixture();

    expect(titles(incidentsOnDay(document, 'mon-api', '2026-11-25'))).toEqual({
      since: '2026-11-26',
    });
    expect(titles(incidentsOnDay(document, 'mon-api', '2026-11-26'))).toEqual(
      []
    );
  });

  it('narrows the window once the renderer caps the recent incidents', () => {
    const document = statusFixture();
    document.incidents.recent = Array.from(
      { length: MAX_RECENT_INCIDENTS },
      (_, index) =>
        resolved(
          `r${index}`,
          '2026-12-03T00:00:00Z',
          `2026-12-0${index < 10 ? 4 : 5}T00:00:00Z`,
          ['mon-web']
        )
    );

    expect(incidentCoverageStart(document)).toBe(
      Date.parse('2026-12-04T00:00:00Z')
    );
    expect(titles(incidentsOnDay(document, 'mon-web', '2026-12-03'))).toEqual({
      since: '2026-12-04',
    });
  });

  it('lists nothing when the render time is unreadable', () => {
    const document = statusFixture();
    document.generated_at = 'yesterday';

    expect(titles(incidentsOnDay(document, 'mon-api', '2026-12-09'))).toEqual({
      since: null,
    });
  });
});
