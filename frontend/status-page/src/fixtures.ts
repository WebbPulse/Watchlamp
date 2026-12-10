import type { DailyBar, StatusDocument } from './status';

/**
 * Builds 90 days of bars ending on 2026-12-09, all operational except the given overrides.
 *
 * @param overrides - Bars to replace, by index from the oldest.
 * @returns The bars.
 */
export function ninetyBars(
  overrides: ReadonlyMap<number, DailyBar> = new Map()
) {
  const end = Date.UTC(2026, 11, 9);
  return Array.from({ length: 90 }, (_, index): DailyBar => {
    const day = new Date(end - (89 - index) * 86_400_000)
      .toISOString()
      .slice(0, 10);
    return overrides.get(index) ?? { day, uptime: 100, status: 'operational' };
  });
}

/**
 * Builds a status document like the renderer publishes, with one open and one recent incident and
 * one maintenance window.
 *
 * @returns A fresh document.
 */
export function statusFixture(): StatusDocument {
  return {
    schema_version: 1,
    generated_at: '2026-12-09T12:00:00Z',
    page: {
      title: 'Acme status',
      slug: 'acme',
      theme: { mode: 'auto', accent_color: '#2563eb' },
    },
    status: 'degraded',
    components: [
      {
        id: 'mon-api',
        name: 'API',
        group: 'Core',
        status: 'degraded',
        uptime_90d: 99.5,
        bars: ninetyBars(
          new Map([
            [0, { day: '2026-09-11', uptime: null, status: 'no_data' }],
            [89, { day: '2026-12-09', uptime: 98.5, status: 'outage' }],
          ])
        ),
      },
      {
        id: 'mon-web',
        name: 'Website',
        group: null,
        status: 'operational',
        uptime_90d: 100,
        bars: ninetyBars(),
      },
      {
        id: 'mon-db',
        name: 'Database',
        group: 'Core',
        status: 'maintenance',
        uptime_90d: null,
        bars: ninetyBars(),
      },
    ],
    incidents: {
      open: [
        {
          id: 'inc-open',
          title: 'Elevated API errors',
          status: 'identified',
          started_at: '2026-12-09T11:00:00Z',
          resolved_at: null,
          components: ['mon-api'],
          updates: [
            {
              status: 'identified',
              body: 'Found it: **bad deploy** &lt;script&gt;alert(1)&lt;/script&gt;',
              posted_at: '2026-12-09T11:30:00Z',
            },
            {
              status: 'investigating',
              body: 'Looking into it.',
              posted_at: '2026-12-09T11:00:00Z',
            },
          ],
        },
      ],
      recent: [
        {
          id: 'inc-old',
          title: 'Website slow',
          status: 'resolved',
          started_at: '2026-12-01T10:00:00Z',
          resolved_at: '2026-12-01T11:00:00Z',
          components: ['mon-web'],
          updates: [
            {
              status: 'resolved',
              body: 'Fixed.',
              posted_at: '2026-12-01T11:00:00Z',
            },
          ],
        },
      ],
    },
    maintenance: [
      {
        id: 'mw-1',
        title: 'Database upgrade',
        description: 'Upgrading the *database*.',
        starts_at: '2026-12-09T11:00:00Z',
        ends_at: '2026-12-09T13:00:00Z',
        phase: 'in_progress',
        components: ['mon-db'],
      },
    ],
  };
}
