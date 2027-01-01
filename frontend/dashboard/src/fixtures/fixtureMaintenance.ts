/**
 * The maintenance windows of the fixture data source, held in memory until
 * the page reloads.
 */

import type { ApiError } from '@webbpulse/api-client';

import { MAINTENANCE_PAGE_SIZE, type MaintenanceApi } from '../maintenance/api';
import type { MaintenanceWindow } from '../maintenance/schemas';

/** An upcoming window, in every scenario but the empty one. */
export const FIXTURE_WINDOW: MaintenanceWindow = {
  maintenance_id: 'mnt_database_upgrade',
  org_id: 'org_fixture',
  title: 'Database upgrade',
  description: 'Checkout & search may be slow.',
  starts_at: '2027-02-02T22:00:00Z',
  ends_at: '2027-02-02T23:30:00Z',
  components: ['mon_checkout_api'],
  version: 1,
  created_at: '2026-12-20T09:00:00Z',
  updated_at: '2026-12-20T09:00:00Z',
};

/** How many milliseconds are in an hour. */
const HOUR_MS = 3_600_000;

/**
 * Builds the default scenario's windows, one in each phase, oldest first.
 *
 * @param now - The moment they are built around, in epoch milliseconds.
 * @returns The windows.
 */
function seedWindows(now: number): readonly MaintenanceWindow[] {
  const hoursFromNow = (hours: number) =>
    new Date(now + hours * HOUR_MS).toISOString();
  return [
    {
      ...FIXTURE_WINDOW,
      maintenance_id: 'mnt_certificate_renewal',
      title: 'Certificate renewal',
      description: '',
      starts_at: hoursFromNow(-50),
      ends_at: hoursFromNow(-49),
    },
    FIXTURE_WINDOW,
    {
      ...FIXTURE_WINDOW,
      maintenance_id: 'mnt_search_reindex',
      title: 'Search reindex',
      description: '',
      starts_at: hoursFromNow(-1),
      ends_at: hoursFromNow(2),
    },
  ];
}

/** What {@link createFixtureMaintenance} shares with the rest of the fixture source. */
export interface FixtureMaintenanceOptions {
  /** Whether the org starts with no windows. */
  readonly isEmpty: boolean;
  /** Waits out the answer delay, or fails the call. */
  readonly answer: (path: string, signal?: AbortSignal) => Promise<void>;
  /** Builds an error in the API's envelope. */
  readonly refuse: (
    status: number,
    code: string,
    message: string,
    path: string
  ) => ApiError;
}

/**
 * Builds the fixture maintenance client, which versions windows as the API does.
 *
 * @param options - The shared delay and error builder.
 * @returns The client.
 */
export function createFixtureMaintenance({
  isEmpty,
  answer,
  refuse,
}: FixtureMaintenanceOptions): MaintenanceApi {
  const windows = new Map(
    (isEmpty ? [] : seedWindows(Date.now())).map((window) => [
      window.maintenance_id,
      window,
    ])
  );
  let scheduled = 0;

  /**
   * Waits, then finds a window or refuses with 404.
   *
   * @param maintenanceId - The window's ID.
   * @param signal - Aborts the wait.
   * @returns The window.
   */
  const find = async (maintenanceId: string, signal?: AbortSignal) => {
    const path = `/v1/maintenance/${maintenanceId}`;
    await answer(path, signal);
    const window = windows.get(maintenanceId);
    if (window === undefined) {
      throw refuse(404, 'NOT_FOUND', 'Maintenance window not found.', path);
    }
    return window;
  };

  return {
    async list({ cursor, limit = MAINTENANCE_PAGE_SIZE, signal } = {}) {
      await answer('/v1/maintenance', signal);
      const newestFirst = [...windows.values()].reverse();
      const start = cursor === undefined ? 0 : Number(cursor);
      const end = start + limit;
      return {
        items: newestFirst.slice(start, end),
        next_cursor: end < newestFirst.length ? String(end) : null,
        total: cursor === undefined ? newestFirst.length : null,
        total_is_lower_bound: false,
      };
    },
    async schedule(body) {
      await answer('/v1/maintenance');
      scheduled += 1;
      const now = new Date().toISOString();
      const window: MaintenanceWindow = {
        ...body,
        maintenance_id: `mnt_scheduled_${scheduled}`,
        org_id: FIXTURE_WINDOW.org_id,
        version: 1,
        created_at: now,
        updated_at: now,
      };
      windows.set(window.maintenance_id, window);
      return window;
    },
    get: (maintenanceId, options = {}) => find(maintenanceId, options.signal),
    async update(maintenanceId, { version, ...changes }) {
      const current = await find(maintenanceId);
      if (version !== current.version) {
        throw refuse(
          409,
          'VERSION_CONFLICT',
          'The maintenance window changed since it was read.',
          `/v1/maintenance/${maintenanceId}`
        );
      }
      const window: MaintenanceWindow = {
        ...current,
        title: changes.title ?? current.title,
        description: changes.description ?? current.description,
        starts_at: changes.starts_at ?? current.starts_at,
        ends_at: changes.ends_at ?? current.ends_at,
        components: changes.components ?? current.components,
        version: version + 1,
        updated_at: new Date().toISOString(),
      };
      windows.set(maintenanceId, window);
      return window;
    },
    async cancel(maintenanceId) {
      await find(maintenanceId);
      windows.delete(maintenanceId);
    },
  };
}
