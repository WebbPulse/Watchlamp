import { describe, expect, it } from 'vitest';
import { DEV_API_BASE_URL, readApiBaseUrl } from './config';

describe('readApiBaseUrl', () => {
  it('returns the configured URL without a trailing slash', () => {
    expect(
      readApiBaseUrl({
        DEV: false,
        VITE_API_BASE_URL: 'https://api.example.test/',
      })
    ).toBe('https://api.example.test');
  });

  it('falls back to the local backend on the dev server', () => {
    expect(readApiBaseUrl({ DEV: true })).toBe(DEV_API_BASE_URL);
  });

  it('prefers the configured URL on the dev server', () => {
    expect(
      readApiBaseUrl({ DEV: true, VITE_API_BASE_URL: 'http://127.0.0.1:9000' })
    ).toBe('http://127.0.0.1:9000');
  });

  it('refuses a production build with no URL', () => {
    expect(() =>
      readApiBaseUrl({ DEV: false, VITE_API_BASE_URL: ' ' })
    ).toThrow('VITE_API_BASE_URL is not set');
  });

  it('refuses a relative URL', () => {
    expect(() =>
      readApiBaseUrl({ DEV: false, VITE_API_BASE_URL: '/api' })
    ).toThrow('not an absolute URL');
  });

  it('refuses a non-http scheme', () => {
    expect(() =>
      readApiBaseUrl({
        DEV: false,
        VITE_API_BASE_URL: 'ftp://api.example.test',
      })
    ).toThrow('must be http or https');
  });
});
