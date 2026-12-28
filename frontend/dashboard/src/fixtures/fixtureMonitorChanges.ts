/**
 * The monitor writes of the fixture data source. They change the monitors the
 * source lists, in memory until the page reloads, and version them as the API
 * does.
 */

import type { z } from 'zod';

import { monitorSchema, type Monitor } from '../api/schemas';
import type { MonitorChangesApi } from '../monitors/api';
import { monitorCreateSchema } from '../monitors/schemas';
import { fixtureError, settle } from './answers';

/** What every custom header value reads as in an answer. */
const REDACTED = '********';

/** What {@link createFixtureMonitorChanges} shares with the rest of the fixture source. */
export interface FixtureMonitorChangesOptions {
  /** How long each call waits before answering, in milliseconds. */
  readonly delayMs: number;
  /** Whether every call fails. */
  readonly isFailing: boolean;
  /** Reads the monitors the source holds. */
  readonly read: () => readonly Monitor[];
  /** Replaces the monitors the source holds. */
  readonly write: (monitors: readonly Monitor[]) => void;
}

/**
 * Stores a monitor as the API answers with it: checked, with its header
 * values redacted.
 *
 * @param monitor - The monitor's fields.
 * @returns The stored monitor.
 */
function stored(monitor: z.input<typeof monitorSchema>): Monitor {
  const parsed = monitorSchema.parse(monitor);
  const headers = Object.fromEntries(
    Object.keys(parsed.check.headers).map((name) => [name, REDACTED])
  );
  return { ...parsed, check: { ...parsed.check, headers } };
}

/**
 * Builds the fixture client for monitor changes.
 *
 * @param options - The delay and the monitors it changes.
 * @returns The client.
 */
export function createFixtureMonitorChanges({
  delayMs,
  isFailing,
  read,
  write,
}: FixtureMonitorChangesOptions): MonitorChangesApi {
  let created = 0;

  /**
   * Waits out the delay, or fails the call in the error scenario.
   *
   * @param method - The HTTP method of the call.
   * @param path - The path called.
   */
  const answer = async (method: string, path: string): Promise<void> => {
    await settle(delayMs);
    if (isFailing) {
      throw fixtureError({
        status: 503,
        code: 'SERVICE_UNAVAILABLE',
        message: 'Monitors are unavailable right now.',
        path,
        method,
      });
    }
  };

  /**
   * Waits, then finds a monitor or refuses with 404.
   *
   * @param method - The HTTP method of the call.
   * @param monitorId - The monitor's ID.
   * @returns The monitor.
   */
  const find = async (method: string, monitorId: string): Promise<Monitor> => {
    const path = `/v1/monitors/${monitorId}`;
    await answer(method, path);
    const monitor = read().find((item) => item.monitor_id === monitorId);
    if (monitor === undefined) {
      throw fixtureError({
        status: 404,
        code: 'NOT_FOUND',
        message: 'Monitor not found.',
        path,
        method,
      });
    }
    return monitor;
  };

  return {
    async create(body) {
      await answer('POST', '/v1/monitors');
      created += 1;
      const now = new Date().toISOString();
      const monitor = stored({
        ...monitorCreateSchema.parse(body),
        monitor_id: `mon_created_${created}`,
        org_id: 'org_fixture',
        state: body.paused === true ? 'paused' : 'pending',
        consecutive_failures: 0,
        shard_id: null,
        version: 1,
        created_at: now,
        updated_at: now,
      });
      write([...read(), monitor]);
      return monitor;
    },
    async update(monitorId, changes) {
      const monitor = await find('PATCH', monitorId);
      if (changes.version !== monitor.version) {
        throw fixtureError({
          status: 409,
          code: 'VERSION_CONFLICT',
          message: 'The monitor changed since it was read.',
          path: `/v1/monitors/${monitorId}`,
          method: 'PATCH',
        });
      }
      const paused = changes.paused ?? monitor.paused;
      const updated = stored({
        ...monitor,
        name: changes.name ?? monitor.name,
        check: changes.check ?? monitor.check,
        interval_s: changes.interval_s ?? monitor.interval_s,
        threshold: changes.threshold ?? monitor.threshold,
        paused,
        state:
          paused === monitor.paused
            ? monitor.state
            : paused
              ? 'paused'
              : 'pending',
        version: monitor.version + 1,
        updated_at: new Date().toISOString(),
      });
      write(
        read().map((item) => (item.monitor_id === monitorId ? updated : item))
      );
      return updated;
    },
    async remove(monitorId) {
      await find('DELETE', monitorId);
      write(read().filter((item) => item.monitor_id !== monitorId));
    },
  };
}
