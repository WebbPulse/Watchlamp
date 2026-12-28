import { describe, expect, it } from 'vitest';

import { describeComponents, describeSource } from './display';

const NAMES = new Map([
  ['a', 'Search'],
  ['b', 'Docs'],
  ['c', 'Billing'],
  ['d', 'Auth'],
]);

describe('describeSource', () => {
  it('names the monitor once its name is known', () => {
    const incident = { source: 'monitor', monitor_id: 'a' } as const;
    expect(describeSource(incident, NAMES)).toBe('Detected by Search');
    expect(describeSource(incident, null)).toBe('Detected by a monitor');
  });

  it('says a person declared a manual incident', () => {
    expect(describeSource({ source: 'manual', monitor_id: null }, NAMES)).toBe(
      'Declared manually'
    );
  });
});

describe('describeComponents', () => {
  it.each([
    [[], 'No components'],
    [['a'], 'Affects Search'],
    [['a', 'b', 'c'], 'Affects Search, Docs, Billing'],
    [['a', 'b', 'c', 'd'], 'Affects Search, Docs, Billing and 1 more'],
    [['a', 'deleted'], 'Affects Search and 1 more'],
    [['deleted'], 'Affects 1 component'],
  ])('words %j', (components, words) => {
    expect(describeComponents(components, NAMES)).toBe(words);
  });

  it('counts while the names are unknown', () => {
    expect(describeComponents(['a', 'b'], null)).toBe('Affects 2 components');
  });
});
