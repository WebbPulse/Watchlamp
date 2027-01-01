import { describe, expect, it } from 'vitest';

import {
  describeAssertion,
  describeHeaderNames,
  describeThreshold,
  formatExpectedStatus,
  formatMs,
} from './config';

describe('formatMs', () => {
  it('keeps milliseconds below a second and seconds above', () => {
    expect(formatMs(850)).toBe('850 ms');
    expect(formatMs(10_000)).toBe('10 s');
    expect(formatMs(1_540)).toBe('1.5 s');
  });
});

describe('formatExpectedStatus', () => {
  it('writes codes and ranges in order', () => {
    expect(formatExpectedStatus([{ low: 200, high: 299 }, 304])).toBe(
      '200–299, 304'
    );
    expect(formatExpectedStatus([{ low: 204, high: 204 }])).toBe('204');
  });
});

describe('describeAssertion', () => {
  it('names what the body must hold', () => {
    expect(describeAssertion(null)).toBe('None');
    expect(
      describeAssertion({ kind: 'keyword', keyword: 'ok', match: 'contains' })
    ).toBe('Body contains “ok”');
    expect(
      describeAssertion({
        kind: 'keyword',
        keyword: 'error',
        match: 'not_contains',
      })
    ).toBe('Body does not contain “error”');
    expect(describeAssertion({ kind: 'json_path', path: '$.up' })).toBe(
      'JSON path $.up exists'
    );
    expect(
      describeAssertion({ kind: 'json_path', path: '$.status', equals: 'ok' })
    ).toBe('JSON path $.status equals "ok"');
  });
});

describe('describeHeaderNames', () => {
  it('lists names only, never values', () => {
    const text = describeHeaderNames({
      'X-Trace': 'a',
      Authorization: 'secret',
    });
    expect(text).toBe('Authorization, X-Trace');
    expect(text).not.toContain('secret');
    expect(describeHeaderNames({})).toBe('None');
  });
});

describe('describeThreshold', () => {
  it('reads one failure and many differently', () => {
    expect(describeThreshold(1)).toBe('after 1 failed check');
    expect(describeThreshold(3)).toBe('after 3 failed checks in a row');
  });
});
