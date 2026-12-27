import { describe, expect, it } from 'vitest';

import type { Monitor } from '../api/schemas';
import { fixtureMonitors } from '../fixtures/fixtureApi';
import {
  describeGroupCount,
  describeInterval,
  displayState,
  formatInterval,
  groupMonitors,
  hasBeenChecked,
  quietNotice,
  reportsLastCheck,
  shortTarget,
} from './display';

describe('displayState', () => {
  it('reads the checked states as they are', () => {
    expect(displayState({ paused: false, state: 'up' })).toBe('up');
    expect(displayState({ paused: false, state: 'down' })).toBe('down');
    expect(displayState({ paused: false, state: 'degraded' })).toBe('degraded');
  });

  it('reads a paused monitor as paused whatever its last state', () => {
    expect(displayState({ paused: true, state: 'down' })).toBe('paused');
    expect(displayState({ paused: false, state: 'paused' })).toBe('paused');
  });

  it('reads a monitor waiting on its first check as unknown', () => {
    expect(displayState({ paused: false, state: 'pending' })).toBe('unknown');
    expect(hasBeenChecked({ state: 'pending' })).toBe(false);
    expect(hasBeenChecked({ state: 'up' })).toBe(true);
  });
});

describe('intervals', () => {
  it('writes seconds under a minute and whole minutes above', () => {
    expect(formatInterval(30)).toBe('30s');
    expect(formatInterval(60)).toBe('1m');
    expect(formatInterval(300)).toBe('5m');
    expect(formatInterval(90)).toBe('90s');
  });

  it('describes the interval in words', () => {
    expect(describeInterval(30)).toBe('every 30 seconds');
    expect(describeInterval(60)).toBe('every minute');
    expect(describeInterval(180)).toBe('every 3 minutes');
  });
});

describe('reportsLastCheck', () => {
  it('is false while no monitor carries a check time', () => {
    expect(reportsLastCheck([{}, { last_checked_at: null }])).toBe(false);
  });

  it('is true once any monitor carries one', () => {
    expect(
      reportsLastCheck([{}, { last_checked_at: '2026-12-27T08:00:00Z' }])
    ).toBe(true);
  });
});

/**
 * Builds a monitor in the given state.
 *
 * @param id - Its id.
 * @param state - Its stored state.
 * @param paused - Whether it is paused.
 * @returns The monitor.
 */
function monitorIn(
  id: string,
  state: Monitor['state'],
  paused = false
): Monitor {
  return { ...fixtureMonitors()[0]!, monitor_id: id, state, paused };
}

describe('groupMonitors', () => {
  it('puts down first, then degraded, waiting, up and paused', () => {
    const groups = groupMonitors([
      monitorIn('up-1', 'up'),
      monitorIn('paused-down', 'down', true),
      monitorIn('degraded-1', 'degraded'),
      monitorIn('pending-1', 'pending'),
      monitorIn('down-1', 'down'),
      monitorIn('up-2', 'up'),
      monitorIn('down-2', 'down'),
    ]);

    expect(
      groups.map(({ key, monitors }) => [
        key,
        monitors.map((monitor) => monitor.monitor_id),
      ])
    ).toEqual([
      ['attention', ['down-1', 'down-2', 'degraded-1']],
      ['waiting', ['pending-1']],
      ['quiet', ['up-1', 'up-2']],
      ['paused', ['paused-down']],
    ]);
  });

  it('leaves out groups with nothing in them', () => {
    expect(groupMonitors([])).toEqual([]);
    expect(
      groupMonitors([monitorIn('up-1', 'up')]).map((group) => group.key)
    ).toEqual(['quiet']);
  });
});

describe('describeGroupCount', () => {
  it('claims a count only once every page is loaded', () => {
    expect(describeGroupCount(3, false)).toBe('3');
    expect(describeGroupCount(3, true)).toBe('3 shown');
  });
});

describe('quietNotice', () => {
  const up: Pick<Monitor, 'state' | 'paused'> = { state: 'up', paused: false };

  it('says all is quiet once everything is loaded', () => {
    expect(quietNotice([up], false)?.title).toBe('All quiet.');
  });

  it('speaks only for what is shown while pages remain', () => {
    expect(quietNotice([up], true)?.title).toBe('Quiet so far.');
  });

  it('is absent while a monitor is down or degraded, or none is up', () => {
    expect(quietNotice([up, { ...up, state: 'down' }], false)).toBeNull();
    expect(quietNotice([up, { ...up, state: 'degraded' }], false)).toBeNull();
    expect(quietNotice([{ ...up, state: 'pending' }], false)).toBeNull();
    expect(quietNotice([], false)).toBeNull();
  });

  it('ignores a paused monitor that was last down', () => {
    expect(
      quietNotice([up, { state: 'down', paused: true }], false)
    ).not.toBeNull();
  });
});

describe('shortTarget', () => {
  it('drops https and keeps any other scheme', () => {
    expect(shortTarget('https://api.example.com/health')).toBe(
      'api.example.com/health'
    );
    expect(shortTarget('http://api.example.com/')).toBe(
      'http://api.example.com/'
    );
  });
});
