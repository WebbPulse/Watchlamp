import { describe, expect, it } from 'vitest';

import {
  addHeaderRow,
  checkHeaders,
  headerRowsFrom,
  REDACTED,
  type HeaderRow,
} from './headerRows';
import type { TargetOrigin } from './target';

/** The URL still points where the stored one does. */
const HOME: TargetOrigin = { current: 'https://example.com', isNew: false };

/**
 * A header typed in the form.
 *
 * @param name - The name.
 * @param value - The value.
 * @param id - The row's id.
 * @returns The row.
 */
function typed(name: string, value: string, id = 9): HeaderRow {
  return { id, name, value, isStored: false, valueOrigin: null };
}

describe('headerRowsFrom', () => {
  it('drops whatever was answered as the value', () => {
    const rows = headerRowsFrom({ Authorization: 'Bearer leaked' });

    expect(rows).toEqual([
      {
        id: 0,
        name: 'Authorization',
        value: null,
        isStored: true,
        valueOrigin: null,
      },
    ]);
  });
});

describe('addHeaderRow', () => {
  it('gives every row its own id', () => {
    const rows = addHeaderRow(headerRowsFrom({ A: REDACTED, B: REDACTED }));

    expect(addHeaderRow(rows.slice(1)).map(({ id }) => id)).toEqual([1, 2, 3]);
    expect(addHeaderRow([])).toEqual([typed('', '', 0)]);
  });
});

describe('checkHeaders', () => {
  it('keeps, replaces, removes and adds by the API contract', () => {
    const [kept, replaced] = headerRowsFrom({
      'X-Kept': REDACTED,
      'X-Replaced': REDACTED,
      'X-Removed': REDACTED,
    });

    expect(
      checkHeaders(
        [
          kept!,
          { ...replaced!, value: ' new ', valueOrigin: HOME.current },
          typed(' X-Added ', 'added'),
        ],
        HOME
      ).headers
    ).toEqual({
      'X-Kept': REDACTED,
      'X-Replaced': 'new',
      'X-Added': 'added',
    });
  });

  it.each(['', 'X Key', 'X-Clé', 'X-Key:', 'host', 'x-stored'])(
    'refuses the name %j',
    (name) => {
      const { headers, errors } = checkHeaders(
        [typed(name, 'value'), ...headerRowsFrom({ 'X-Stored': REDACTED })],
        HOME
      );

      expect(headers).toBeNull();
      expect(errors?.get(9)?.name).toBeDefined();
      expect(errors?.get(9)?.value).toBeUndefined();
    }
  );

  it('refuses the second of two new headers with one name', () => {
    const { errors } = checkHeaders(
      [typed('X-Key', 'a', 1), typed('x-key', 'b', 2)],
      HOME
    );

    expect([...(errors?.keys() ?? [])]).toEqual([2]);
  });

  it.each(['', '  ', REDACTED, 'café', 'a\r\nX-Other: b'])(
    'refuses the value %j',
    (value) => {
      const [stored] = headerRowsFrom({ 'X-Key': REDACTED });

      expect(
        checkHeaders(
          [{ ...stored!, value, valueOrigin: HOME.current }],
          HOME
        ).errors?.get(0)?.value
      ).toBeDefined();
      expect(
        checkHeaders([typed('X-Other', value)], HOME).errors?.get(9)?.value
      ).toBeDefined();
    }
  );
});
