import { describe, expect, it } from 'vitest';

import type { Assertion, CheckConfig } from '../../api/schemas';
import {
  checkExpectations,
  EMPTY_EXPECTATIONS,
  expectationsFrom,
  type ExpectationDraft,
} from './expectations';

/**
 * Checks the inputs' defaults with some values replaced, on a GET.
 *
 * @param values - The replacements.
 * @returns What the check made of them.
 */
function checked(values: Partial<ExpectationDraft>) {
  return checkExpectations({
    ...EMPTY_EXPECTATIONS,
    method: 'GET',
    ...values,
  });
}

describe('expected status codes', () => {
  it('takes codes and ranges together', () => {
    expect(
      checked({ expectedStatus: ' 200 - 299,304, 400–404 ' }).check
        ?.expected_status
    ).toEqual([{ low: 200, high: 299 }, 304, { low: 400, high: 404 }]);
  });

  it.each(['', '99', '600', '200,', '200-', '2xx', '200 201', '299-200'])(
    'refuses %j',
    (expectedStatus) => {
      const { check, errors } = checked({ expectedStatus });

      expect(check).toBeNull();
      expect(Object.keys(errors ?? {})).toEqual(['expectedStatus']);
    }
  );
});

describe('body checks', () => {
  it.each<[string, Assertion | null]>([
    ['none', null],
    ['contains', { kind: 'keyword', keyword: ' ok ', match: 'contains' }],
    [
      'not contains',
      { kind: 'keyword', keyword: 'error', match: 'not_contains' },
    ],
    ['path exists', { kind: 'json_path', path: '$.up' }],
    ['text', { kind: 'json_path', path: '$.a[0].b-c', equals: 'all good' }],
    ['text like a number', { kind: 'json_path', path: '$', equals: '42' }],
    ['empty text', { kind: 'json_path', path: '$', equals: '' }],
    ['spaced text', { kind: 'json_path', path: '$', equals: ' a ' }],
    ['number', { kind: 'json_path', path: '$', equals: 42 }],
    ['boolean', { kind: 'json_path', path: '$', equals: false }],
    ['null', { kind: 'json_path', path: '$', equals: null }],
    ['object', { kind: 'json_path', path: '$', equals: { b: [1], a: null } }],
  ])('round-trips %s', (_, assertion) => {
    const stored: Pick<CheckConfig, 'expected_status' | 'assertion'> = {
      expected_status: [204, { low: 300, high: 300 }],
      assertion,
    };

    const { check } = checked(expectationsFrom(stored));

    expect(JSON.stringify(check)).toBe(JSON.stringify(stored));
  });

  it.each<[Partial<ExpectationDraft>, keyof ExpectationDraft]>([
    [{ bodyCheck: 'contains' }, 'keyword'],
    [{ bodyCheck: 'not_contains' }, 'keyword'],
    [{ bodyCheck: 'json_exists', jsonPath: 'status' }, 'jsonPath'],
    [{ bodyCheck: 'json_exists', jsonPath: '$..status' }, 'jsonPath'],
    [{ bodyCheck: 'json_equals', jsonPath: '$.a' }, 'jsonEquals'],
    [
      {
        bodyCheck: 'json_equals',
        jsonPath: '$.a',
        jsonEquals: '12345678901234567890',
      },
      'jsonEquals',
    ],
    [
      {
        bodyCheck: 'json_equals',
        jsonPath: '$.a',
        jsonEquals: '{"ids": [1, 12345678901234567890]}',
      },
      'jsonEquals',
    ],
  ])('refuses %j', (values, field) => {
    const { check, errors } = checked(values);

    expect(check).toBeNull();
    expect(Object.keys(errors ?? {})).toEqual([field]);
  });

  it('refuses a body check on HEAD, whose answer has no body', () => {
    const { errors } = checkExpectations({
      ...EMPTY_EXPECTATIONS,
      method: 'HEAD',
      bodyCheck: 'contains',
      keyword: 'ok',
    });

    expect(errors).toEqual({
      bodyCheck: 'A HEAD answer has no body. Use another method.',
    });
  });
});
