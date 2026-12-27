import { describe, expect, it, vi } from 'vitest';
import { statusFixture } from './fixtures';
import {
  InvalidStatusDocumentError,
  STALE_AFTER_MS,
  StatusPageNotFoundError,
  documentAge,
  fetchStatusDocument,
  isStale,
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

describe('fetchStatusDocument failures', () => {
  it.each([403, 404])('raises not-found on %i', async (code) => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(new Response(null, { status: code }))
    );

    const failure = fetchStatusDocument(undefined, fetcher);

    await expect(failure).rejects.toBeInstanceOf(StatusPageNotFoundError);
    await expect(failure).rejects.toMatchObject({ status: code });
  });

  it('raises a plain error on a server failure', async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(new Response(null, { status: 503 }))
    );

    const failure = fetchStatusDocument(undefined, fetcher);

    await expect(failure).rejects.toThrow('status.json returned 503.');
    await expect(failure).rejects.not.toBeInstanceOf(StatusPageNotFoundError);
  });

  it('lets a network failure through', async () => {
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.reject(new TypeError('Failed to fetch'))
    );

    await expect(fetchStatusDocument(undefined, fetcher)).rejects.toThrow(
      'Failed to fetch'
    );
  });
});

describe('staleness', () => {
  const generated = Date.parse('2026-12-09T12:00:00Z');
  const document = { generated_at: '2026-12-09T12:00:00Z' };

  it('allows a missed nightly render plus two hours of grace', () => {
    expect(STALE_AFTER_MS).toBe(26 * 60 * 60 * 1000);
  });

  it('is fresh up to the threshold and stale past it', () => {
    expect(isStale(document, generated)).toBe(false);
    expect(isStale(document, generated + STALE_AFTER_MS)).toBe(false);
    expect(isStale(document, generated + STALE_AFTER_MS + 1)).toBe(true);
  });

  it('measures the age and never reads a future render as negative', () => {
    expect(documentAge(document, generated + 90_000)).toBe(90_000);
    expect(documentAge(document, generated - 90_000)).toBe(0);
  });

  it('treats an unreadable render time as stale', () => {
    const unreadable = { generated_at: 'yesterday' };

    expect(documentAge(unreadable, generated)).toBeNull();
    expect(isStale(unreadable, generated)).toBe(true);
  });
});
