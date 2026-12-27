import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  fromLocalInput,
  resolveTime,
  toLocalInput,
  viewerTimeZone,
} from './times';

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('timezone conversion', () => {
  it.each([
    ['UTC', '2027-01-05T22:30'],
    ['America/New_York', '2027-01-05T17:30'],
    ['Asia/Kolkata', '2027-01-06T04:00'],
  ])('shows and stores the same instant in %s', (zone, local) => {
    vi.stubEnv('TZ', zone);

    expect(toLocalInput('2027-01-05T22:30:00Z')).toBe(local);
    expect(fromLocalInput(local)).toEqual({
      iso: '2027-01-05T22:30:00.000Z',
      problem: null,
    });
  });

  it('follows daylight saving within one zone', () => {
    vi.stubEnv('TZ', 'America/New_York');

    expect(fromLocalInput('2027-01-05T09:00').iso).toBe(
      '2027-01-05T14:00:00.000Z'
    );
    expect(fromLocalInput('2027-07-05T09:00').iso).toBe(
      '2027-07-05T13:00:00.000Z'
    );
  });

  it('refuses a time the clocks skip', () => {
    vi.stubEnv('TZ', 'America/New_York');

    expect(fromLocalInput('2027-03-14T02:30')).toEqual({
      iso: null,
      problem: 'skipped',
    });
  });

  it('refuses an empty or unreadable value', () => {
    expect(fromLocalInput('').problem).toBe('missing');
    expect(fromLocalInput('soon').problem).toBe('missing');
  });

  it('names the timezone the viewer is in', () => {
    vi.stubEnv('TZ', 'Asia/Kolkata');

    expect(['Asia/Kolkata', 'Asia/Calcutta']).toContain(viewerTimeZone());
  });
});

describe('resolveTime', () => {
  it('keeps the seconds and the repeated hour of an untouched input', () => {
    vi.stubEnv('TZ', 'America/New_York');
    const secondPass = '2027-11-07T06:30:15Z';

    expect(resolveTime(toLocalInput(secondPass), secondPass).iso).toBe(
      secondPass
    );
  });

  it('reads an edited input', () => {
    vi.stubEnv('TZ', 'UTC');

    expect(resolveTime('2027-01-05T23:00', '2027-01-05T22:30:15Z').iso).toBe(
      '2027-01-05T23:00:00.000Z'
    );
  });
});
