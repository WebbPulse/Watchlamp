import { describe, expect, it } from 'vitest';

import {
  describeInterval,
  displayState,
  formatInterval,
  hasBeenChecked,
  reportsLastCheck,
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
