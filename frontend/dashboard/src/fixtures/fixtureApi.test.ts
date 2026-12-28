import { ApiError } from '@webbpulse/api-client';
import { describe, expect, it } from 'vitest';

import { monitorSchema } from '../api/schemas';
import {
  createFixtureApi,
  fixtureMonitors,
  fixtureScenarioFrom,
} from './fixtureApi';

describe('createFixtureApi', () => {
  it('marks itself as fixture data', () => {
    expect(createFixtureApi().source).toBe('fixture');
  });

  it('holds only monitors the API schema accepts', () => {
    for (const monitor of fixtureMonitors()) {
      expect(monitorSchema.safeParse(monitor).success).toBe(true);
    }
  });

  it('pages through every monitor by cursor', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const seen: string[] = [];
    let cursor: string | undefined;
    do {
      const page = await api.listMonitors({ cursor, limit: 10 });
      seen.push(...page.items.map((item) => item.monitor_id));
      cursor = page.next_cursor ?? undefined;
    } while (cursor !== undefined);

    expect(seen).toEqual(fixtureMonitors().map((item) => item.monitor_id));
  });

  it('answers the empty scenario with no monitors', async () => {
    const api = createFixtureApi({ scenario: 'empty', delayMs: 0 });

    await expect(api.listMonitors()).resolves.toEqual({
      items: [],
      next_cursor: null,
    });
  });

  it('lists and counts only what a filter keeps, across pages', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const up = fixtureMonitors().filter((item) => item.state === 'up');

    const first = await api.listMonitors({ states: ['up'], limit: 2 });
    const second = await api.listMonitors({
      states: ['up'],
      limit: 2,
      cursor: first.next_cursor ?? undefined,
    });

    expect(first.total).toBe(up.length);
    expect(second.total).toBeUndefined();
    expect(
      [...first.items, ...second.items].map((item) => item.monitor_id)
    ).toEqual(up.slice(0, 4).map((item) => item.monitor_id));
  });

  it('searches the name and address in any case', async () => {
    const api = createFixtureApi({ delayMs: 0 });

    const byName = await api.listMonitors({ search: 'CHECKOUT api' });
    const byAddress = await api.listMonitors({ search: '/V2/checkout' });

    expect(byName.items.map((item) => item.name)).toContain('Checkout API');
    expect(byAddress.items.map((item) => item.name)).toContain('Checkout API');
  });

  it('answers the quiet scenario with one page and nothing down or degraded', async () => {
    const api = createFixtureApi({ scenario: 'quiet', delayMs: 0 });

    const page = await api.listMonitors();
    const states = new Set(page.items.map((item) => item.state));
    expect(page.next_cursor).toBeNull();
    expect(states).toContain('up');
    expect(states).not.toContain('down');
    expect(states).not.toContain('degraded');
  });

  it('fails every read in the error scenario', async () => {
    const api = createFixtureApi({ scenario: 'error', delayMs: 0 });

    await expect(api.listMonitors()).rejects.toBeInstanceOf(ApiError);
  });

  it('answers an unknown monitor with a 404', async () => {
    const api = createFixtureApi({ delayMs: 0 });

    await expect(api.getMonitor('nope')).rejects.toMatchObject({
      status: 404,
    });
  });

  it('answers check history for a monitor created since it started', async () => {
    const api = createFixtureApi({ delayMs: 0 });
    const [listed] = fixtureMonitors();
    const created = await api.monitorChanges.create({
      name: 'Checkout',
      check: { ...listed!.check, headers: {} },
    });

    await expect(api.checks.list(created.monitor_id)).resolves.toMatchObject({
      items: [],
      next_cursor: null,
    });
    await api.monitorChanges.remove(created.monitor_id);
    await expect(api.checks.list(created.monitor_id)).rejects.toMatchObject({
      status: 404,
    });
  });

  it('stops waiting when the caller aborts', async () => {
    const api = createFixtureApi({ delayMs: 10_000 });
    const controller = new AbortController();
    const read = api.listMonitors({ signal: controller.signal });

    controller.abort();

    await expect(read).rejects.toThrow('Aborted');
  });
});

describe('fixtureScenarioFrom', () => {
  it('reads a known scenario and falls back to the default', () => {
    expect(fixtureScenarioFrom('?fixture=empty')).toBe('empty');
    expect(fixtureScenarioFrom('?fixture=error')).toBe('error');
    expect(fixtureScenarioFrom('?fixture=bogus')).toBe('default');
    expect(fixtureScenarioFrom('')).toBe('default');
  });
});
