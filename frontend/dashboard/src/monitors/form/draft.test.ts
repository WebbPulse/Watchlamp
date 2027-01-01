import { describe, expect, it } from 'vitest';

import type { Monitor } from '../../api/schemas';
import { fixtureMonitors } from '../../fixtures/fixtureApi';
import {
  changeFrom,
  checkDraft,
  draftFrom,
  EMPTY_DRAFT,
  type MonitorDraft,
} from './draft';

const VALID: MonitorDraft = {
  ...EMPTY_DRAFT,
  name: 'API',
  url: 'https://example.com/health',
};

const BASE = fixtureMonitors()[0]!;
const STORED: Monitor = {
  ...BASE,
  version: 7,
  check: {
    ...BASE.check,
    method: 'POST',
    headers: { Authorization: '********' },
    body: '{"probe":true}',
    expected_status: [{ low: 200, high: 204 }],
    assertion: { kind: 'keyword', keyword: 'ok', match: 'contains' },
  },
};

describe('checkDraft', () => {
  it('builds the whole monitor from a valid draft', () => {
    expect(checkDraft({ ...VALID, name: '  API  ' }, null)).toEqual({
      errors: null,
      body: {
        name: 'API',
        check: {
          method: 'GET',
          url: 'https://example.com/health',
          headers: {},
          timeout_ms: 10000,
          expected_status: [{ low: 200, high: 399 }],
          assertion: null,
          follow_redirects: false,
          max_latency_ms: null,
        },
        interval_s: 300,
        threshold: 2,
      },
    });
  });

  it.each<[keyof MonitorDraft, string]>([
    ['name', '   '],
    ['name', 'n'.repeat(201)],
    ['threshold', '0'],
    ['threshold', '11'],
    ['threshold', '1.5'],
    ['threshold', ''],
    ['timeoutMs', '0'],
    ['timeoutMs', '30001'],
    ['timeoutMs', '1e3'],
    ['maxLatencyMs', '0'],
    ['maxLatencyMs', '-5'],
    ['maxLatencyMs', 'fast'],
    ['url', ''],
    ['url', 'example.com'],
    ['url', 'ftp://example.com'],
    ['url', 'https://user:pw@example.com'],
    ['url', 'https://example.com:22/'],
    ['url', 'http://localhost/'],
    ['url', 'https://db.internal/'],
    ['url', `https://example.com/${'a'.repeat(2083)}`],
  ])('refuses %s %j', (field, value) => {
    const { body, errors } = checkDraft({ ...VALID, [field]: value }, null);

    expect(body).toBeNull();
    expect(Object.keys(errors ?? {})).toEqual([field]);
  });

  it.each<[keyof MonitorDraft, string]>([
    ['name', 'n'.repeat(200)],
    ['threshold', '1'],
    ['threshold', '10'],
    ['timeoutMs', '30000'],
    ['maxLatencyMs', '1'],
    ['url', 'http://example.com:8080/a?b=c'],
    ['url', 'https://example.com:443/'],
  ])('takes %s %j', (field, value) => {
    expect(checkDraft({ ...VALID, [field]: value }, null).errors).toBeNull();
  });
});

describe('changeFrom', () => {
  /**
   * Checks an edited draft of the stored monitor and builds the change.
   *
   * @param edit - The edited fields.
   * @returns The change, or null.
   */
  function changeAfter(edit: Partial<MonitorDraft>) {
    const { body } = checkDraft({ ...draftFrom(STORED), ...edit }, STORED);
    expect(body).not.toBeNull();
    return changeFrom(body!, STORED);
  }

  it('is nothing when the form was not touched', () => {
    expect(changeAfter({})).toBeNull();
  });

  it('names only the fields that differ', () => {
    expect(changeAfter({ name: 'Renamed', interval: 60 })).toEqual({
      version: 7,
      name: 'Renamed',
      interval_s: 60,
    });
  });

  it('sends a changed check whole, keeping what the form does not show', () => {
    expect(changeAfter({ timeoutMs: '5000' })).toEqual({
      version: 7,
      check: { ...STORED.check, timeout_ms: 5000 },
    });
  });
});
