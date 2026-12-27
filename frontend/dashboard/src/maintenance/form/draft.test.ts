import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FIXTURE_WINDOW } from '../../fixtures/fixtureMaintenance';
import {
  changeFrom,
  checkDraft,
  draftFrom,
  EMPTY_DRAFT,
  unescapeStored,
  type MaintenanceDraft,
} from './draft';

const DRAFT: MaintenanceDraft = {
  title: ' Upgrade ',
  description: 'Slow *search*',
  startsAt: '2027-01-05T22:00',
  endsAt: '2027-01-05T23:00',
  components: ['mon_1'],
};

beforeEach(() => {
  vi.stubEnv('TZ', 'UTC');
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('checkDraft', () => {
  it('builds the window to send, in UTC', () => {
    expect(checkDraft(DRAFT, null).body).toEqual({
      title: 'Upgrade',
      description: 'Slow *search*',
      starts_at: '2027-01-05T22:00:00.000Z',
      ends_at: '2027-01-05T23:00:00.000Z',
      components: ['mon_1'],
    });
  });

  it('names every field an empty form is missing', () => {
    expect(checkDraft(EMPTY_DRAFT, null).errors).toEqual({
      title: 'Enter a title.',
      startsAt: 'Enter a date and time for the start.',
      endsAt: 'Enter a date and time for the end.',
      components: 'Choose at least one component.',
    });
  });

  it.each(['2027-01-05T22:00', '2027-01-05T21:59'])(
    'refuses an end at %s, not after the start',
    (endsAt) => {
      expect(checkDraft({ ...DRAFT, endsAt }, null).errors).toEqual({
        endsAt: 'The end must be after the start.',
      });
    }
  );

  it('allows exactly 14 days and no more', () => {
    const atLimit = { ...DRAFT, endsAt: '2027-01-19T22:00' };
    const pastLimit = { ...DRAFT, endsAt: '2027-01-19T22:01' };

    expect(checkDraft(atLimit, null).errors).toBeNull();
    expect(checkDraft(pastLimit, null).errors?.endsAt).toBe(
      'A window can run for at most 14 days.'
    );
  });

  it('refuses text and lists longer than the API takes', () => {
    const { errors } = checkDraft(
      {
        ...DRAFT,
        title: 'x'.repeat(201),
        description: 'x'.repeat(10_001),
        components: Array.from({ length: 101 }, (_, index) => `mon_${index}`),
      },
      null
    );

    expect(errors).toEqual({
      title: 'Use at most 200 characters.',
      description: 'Use at most 10,000 characters.',
      components: 'Choose at most 100 components.',
    });
  });
});

describe('unescapeStored', () => {
  it('undoes one round of escaping and no more', () => {
    expect(
      unescapeStored('a &amp; &lt;b&gt; &quot;c&quot; &#x27;d&#x27;')
    ).toBe(`a & <b> "c" 'd'`);
    expect(unescapeStored('&amp;lt;')).toBe('&lt;');
    expect(unescapeStored('&copy;')).toBe('&copy;');
  });
});

describe('changeFrom', () => {
  /**
   * The change an edited draft of the fixture window makes.
   *
   * @param edits - The edited fields.
   * @returns The change, or null.
   */
  function changeOf(edits: Partial<MaintenanceDraft>) {
    const draft = { ...draftFrom(FIXTURE_WINDOW), ...edits };
    return changeFrom(checkDraft(draft, FIXTURE_WINDOW).body!, FIXTURE_WINDOW);
  }

  it('is nothing for an untouched window', () => {
    expect(changeOf({})).toBeNull();
  });

  it('names only what changed, with the version it was based on', () => {
    expect(changeOf({ title: 'Renamed' })).toEqual({
      version: 1,
      title: 'Renamed',
    });
    expect(changeOf({ endsAt: '2027-02-03T00:00' })).toEqual({
      version: 1,
      ends_at: '2027-02-03T00:00:00.000Z',
    });
  });

  it('sends a cleared description and a changed component list', () => {
    expect(changeOf({ description: '', components: ['mon_2'] })).toEqual({
      version: 1,
      description: '',
      components: ['mon_2'],
    });
  });
});
