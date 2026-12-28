import { afterEach, describe, expect, it, vi } from 'vitest';

import { FIXTURE_WINDOW } from '../../fixtures/fixtureMaintenance';
import {
  describeComponents,
  describePhaseCount,
  describeWindowCount,
  formatWindowTimes,
} from './display';

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('formatWindowTimes', () => {
  it.each([
    ['America/New_York', 'Feb 2, 2027, 5:00 – 6:30 PM'],
    ['Europe/Paris', 'Feb 2, 2027, 11:00 PM – Feb 3, 2027, 12:30 AM'],
  ])('writes the times in %s', (zone, text) => {
    vi.stubEnv('TZ', zone);

    expect(formatWindowTimes(FIXTURE_WINDOW, 'en-US').replace(/\s/g, ' ')).toBe(
      text
    );
  });
});

describe('describeComponents', () => {
  const names = new Map([
    ['a', 'API'],
    ['b', 'Search'],
    ['c', 'Checkout'],
    ['d', 'Docs'],
  ]);

  it.each([
    [['a'], names, 'API'],
    [['a', 'gone'], names, 'API, Monitor no longer listed'],
    [['a', 'b', 'c', 'd'], names, 'API, Search, Checkout and 1 more'],
    [['a'], null, '1 component'],
    [['a', 'b'], null, '2 components'],
  ])('words %j', (components, known, text) => {
    expect(describeComponents(components, known)).toBe(text);
  });
});

describe('the counts', () => {
  it.each([
    [1, false, { total: 1, isLowerBound: false }, '1 maintenance window'],
    [100, true, { total: 130, isLowerBound: false }, '130 maintenance windows'],
    [2, true, null, '2 shown, more to load'],
    [2, false, null, '2 shown'],
  ])('words %i loaded, more %s, total %j', (loaded, hasMore, total, text) => {
    expect(describeWindowCount(loaded, hasMore, total)).toBe(text);
  });

  it('calls a group’s count a total only once every page is in', () => {
    expect(describePhaseCount(2, true)).toBe('2 shown');
    expect(describePhaseCount(2, false)).toBe('2');
  });
});
