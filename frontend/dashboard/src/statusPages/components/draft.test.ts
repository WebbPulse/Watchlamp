import { describe, expect, it } from 'vitest';

import {
  addComponent,
  fromDraft,
  groupNames,
  MAX_COMPONENTS,
  moveComponent,
  previewSections,
  sameComponents,
  toDraft,
  type DraftComponent,
} from './draft';

/**
 * Builds a draft with one ungrouped component per ID.
 *
 * @param ids - The monitor IDs.
 * @returns The draft.
 */
function draftOf(...ids: string[]): readonly DraftComponent[] {
  return ids.map((id) => ({ monitorId: id, name: id, group: '' }));
}

/**
 * The order of a draft's monitors.
 *
 * @param draft - The draft.
 * @returns The monitor IDs.
 */
function idsOf(draft: readonly DraftComponent[]): string[] {
  return draft.map(({ monitorId }) => monitorId);
}

describe('addComponent', () => {
  it('adds at the end with no public name', () => {
    expect(addComponent(draftOf('a'), 'b').at(-1)).toEqual({
      monitorId: 'b',
      name: '',
      group: '',
    });
  });

  it('adds each monitor once and stops at the limit', () => {
    const one = draftOf('a');
    expect(addComponent(one, 'a')).toBe(one);
    const full = draftOf(
      ...Array.from({ length: MAX_COMPONENTS }, (_, index) => String(index))
    );
    expect(addComponent(full, 'extra')).toBe(full);
  });
});

describe('moveComponent', () => {
  it.each([
    ['a', 1, ['b', 'a', 'c']],
    ['a', 2, ['b', 'c', 'a']],
    ['c', 0, ['c', 'a', 'b']],
    ['b', 9, ['a', 'c', 'b']],
    ['b', -1, ['b', 'a', 'c']],
  ])('moves %s to %i', (id, to, expected) => {
    expect(idsOf(moveComponent(draftOf('a', 'b', 'c'), id, to))).toEqual(
      expected
    );
  });

  it('leaves the list alone for an unknown monitor or the same place', () => {
    const draft = draftOf('a', 'b');
    expect(moveComponent(draft, 'z', 0)).toBe(draft);
    expect(moveComponent(draft, 'a', 0)).toBe(draft);
  });
});

describe('fromDraft', () => {
  it('trims as the API does and stores an empty group as none', () => {
    const stored = fromDraft([
      { monitorId: 'a', name: ' Site ', group: '  ' },
      { monitorId: 'b', name: 'Shop', group: ' Store ' },
    ]);
    expect(stored).toEqual([
      { monitor_id: 'a', name: 'Site', group: null },
      { monitor_id: 'b', name: 'Shop', group: 'Store' },
    ]);
    expect(sameComponents(fromDraft(toDraft(stored)), stored)).toBe(true);
  });
});

describe('groupNames', () => {
  it('lists each group once in page order', () => {
    expect(
      groupNames([
        { monitorId: 'a', name: 'A', group: 'Two' },
        { monitorId: 'b', name: 'B', group: '' },
        { monitorId: 'c', name: 'C', group: 'One' },
        { monitorId: 'd', name: 'D', group: 'Two ' },
      ])
    ).toEqual(['Two', 'One']);
  });
});

describe('previewSections', () => {
  it('gathers a group where it first appears and leaves the rest alone', () => {
    const sections = previewSections([
      { monitor_id: 'a', name: 'A', group: 'Store' },
      { monitor_id: 'b', name: 'B', group: null },
      { monitor_id: 'c', name: 'C', group: 'Store' },
      { monitor_id: 'd', name: 'D', group: null },
    ]);
    expect(
      sections.map(({ name, components }) => [
        name,
        components.map((component) => component.name),
      ])
    ).toEqual([
      ['Store', ['A', 'C']],
      [null, ['B']],
      [null, ['D']],
    ]);
  });
});
