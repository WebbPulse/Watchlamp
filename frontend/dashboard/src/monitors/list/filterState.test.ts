import { describe, expect, it } from 'vitest';

import {
  filterKey,
  MAX_SEARCH_LENGTH,
  readFilter,
  toggleState,
  withFilter,
} from './filterState';

describe('readFilter', () => {
  it('reads the states and the search', () => {
    expect(
      readFilter(new URLSearchParams('state=up,down&q=%20api%20'))
    ).toEqual({ states: ['down', 'up'], search: 'api' });
  });

  it('ignores a state that is not on offer', () => {
    expect(
      readFilter(new URLSearchParams('state=bogus,paused')).states
    ).toEqual(['paused']);
  });

  it('cuts a search to the longest the API accepts', () => {
    const params = new URLSearchParams({ q: 'a'.repeat(500) });

    expect(readFilter(params).search).toHaveLength(MAX_SEARCH_LENGTH);
  });
});

describe('withFilter', () => {
  it('changes one filter and keeps everything else', () => {
    const params = new URLSearchParams('fixture=quiet&state=down&q=api');

    const next = withFilter(params, { states: ['up', 'paused'] });

    expect(next.get('fixture')).toBe('quiet');
    expect(next.get('state')).toBe('up,paused');
    expect(next.get('q')).toBe('api');
  });

  it('drops a filter that narrows nothing', () => {
    const params = new URLSearchParams('state=down&q=api');

    expect(withFilter(params, { states: [], search: '' }).toString()).toBe('');
  });
});

describe('toggleState', () => {
  it('turns a state on and off, in the order of the chips', () => {
    expect(toggleState(['up'], 'down')).toEqual(['down', 'up']);
    expect(toggleState(['down', 'up'], 'up')).toEqual(['down']);
  });
});

describe('filterKey', () => {
  it('is empty only for the unfiltered list and differs by filter', () => {
    expect(filterKey({ states: [], search: '' })).toBe('');
    expect(filterKey({ states: ['up'], search: '' })).not.toBe(
      filterKey({ states: [], search: 'up' })
    );
  });
});
