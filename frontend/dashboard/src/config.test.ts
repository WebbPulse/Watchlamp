import { describe, expect, it } from 'vitest';
import { ConfigError } from '@webbpulse/config';
import { DEV_API_BASE_URL, readApiBaseUrl, readDataSource } from './config';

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
    ).toThrow('VITE_API_BASE_URL is required but was not set');
  });

  it('refuses a relative URL', () => {
    expect(() =>
      readApiBaseUrl({ DEV: false, VITE_API_BASE_URL: '/api' })
    ).toThrow('VITE_API_BASE_URL must be an absolute URL');
  });

  it('reports a misconfiguration as a ConfigError', () => {
    expect(() => readApiBaseUrl({ DEV: false })).toThrow(ConfigError);
  });

  it('refuses a non-http scheme', () => {
    expect(() =>
      readApiBaseUrl({
        DEV: false,
        VITE_API_BASE_URL: 'ftp://api.example.test',
      })
    ).toThrow('must use http or https');
  });
});

describe('readDataSource', () => {
  it('reads the API when nothing is set', () => {
    expect(readDataSource({ DEV: false })).toBe('live');
    expect(readDataSource({ DEV: false, VITE_DATA_SOURCE: ' ' })).toBe('live');
    expect(readDataSource({ DEV: false, VITE_DATA_SOURCE: 'live' })).toBe(
      'live'
    );
  });

  it('turns on fixtures only when asked by name', () => {
    expect(readDataSource({ DEV: true, VITE_DATA_SOURCE: 'fixture' })).toBe(
      'fixture'
    );
  });

  it('refuses any other value', () => {
    expect(() =>
      readDataSource({ DEV: false, VITE_DATA_SOURCE: 'fixtures' })
    ).toThrow(ConfigError);
  });
});
