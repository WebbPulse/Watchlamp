import { describe, expect, it, vi } from 'vitest';
import { statusFixture } from './fixtures';
import {
  InvalidStatusDocumentError,
  fetchStatusDocument,
  parseStatusDocument,
} from './status';

/**
 * Round-trips a value through JSON, as a fetched document would arrive.
 *
 * @param value - The value.
 * @returns The parsed JSON.
 */
function asJson(value: unknown): unknown {
  return JSON.parse(JSON.stringify(value));
}

describe('parseStatusDocument', () => {
  it('accepts a renderer document', () => {
    const document = statusFixture();

    expect(parseStatusDocument(asJson(document))).toEqual(document);
  });

  it('drops fields it does not know', () => {
    const raw = { ...statusFixture(), org_id: 'org-a' };

    expect(parseStatusDocument(asJson(raw))).not.toHaveProperty('org_id');
  });

  it.each([
    ['schema_version', { ...statusFixture(), schema_version: 2 }],
    ['status', { ...statusFixture(), status: 'on_fire' }],
    ['components', { ...statusFixture(), components: {} }],
    [
      'accent colour',
      {
        ...statusFixture(),
        page: {
          ...statusFixture().page,
          theme: { mode: 'auto', accent_color: 'red;background:url(x)' },
        },
      },
    ],
  ])('refuses an invalid %s', (_, raw) => {
    expect(() => parseStatusDocument(asJson(raw))).toThrow(
      InvalidStatusDocumentError
    );
  });

  it('refuses a non-object', () => {
    expect(() => parseStatusDocument([])).toThrow(InvalidStatusDocumentError);
    expect(() => parseStatusDocument(null)).toThrow(InvalidStatusDocumentError);
  });

  it('names where an invalid bar is', () => {
    const raw = statusFixture();
    const broken = asJson(raw);
    const document: unknown = JSON.parse(
      JSON.stringify(broken).replace('"uptime":98.5', '"uptime":101')
    );

    expect(() => parseStatusDocument(document)).toThrow(
      'components[0].bars[89].uptime'
    );
  });
});

describe('fetchStatusDocument', () => {
  it('fetches status.json relative to the page, bypassing stale caches', async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(Response.json(statusFixture()))
    );

    await expect(fetchStatusDocument(undefined, fetcher)).resolves.toEqual(
      statusFixture()
    );
    expect(fetcher).toHaveBeenCalledWith('status.json', { cache: 'no-cache' });
  });

  it('passes the abort signal through to the request', async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(Response.json(statusFixture()))
    );
    const controller = new AbortController();

    await fetchStatusDocument(controller.signal, fetcher);

    expect(fetcher).toHaveBeenCalledWith('status.json', {
      cache: 'no-cache',
      signal: controller.signal,
    });
  });

  it('fails on an error response', async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(new Response('missing', { status: 404 }))
    );

    await expect(fetchStatusDocument(undefined, fetcher)).rejects.toThrow(
      '404'
    );
  });
});
