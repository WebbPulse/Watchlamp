import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SOURCE = ['./app-handler.js', './handler.js']
  .map((name) => readFileSync(new URL(name, import.meta.url), 'utf8'))
  .join('\n');

/**
 * Loads the standalone function the way CloudFront runs it.
 *
 * @returns {(event: object) => object} The function's handler.
 */
function load() {
  return vm.runInContext(`${SOURCE}\nhandler;`, vm.createContext({}));
}

/**
 * Builds a viewer-request event.
 *
 * @param {string | null} host - The Host header, or null to omit it.
 * @param {string} uri - The request path.
 * @param {object} querystring - The parsed query string.
 * @returns {object} The event.
 */
function event(host, uri = '/', querystring = {}) {
  const headers = host === null ? {} : { host: { value: host } };
  return { request: { uri, headers, querystring } };
}

test('redirects the app host to the apex keeping the path', () => {
  const response = load()(event('app.watchlamp.dev', '/orgs/o1/monitors'));
  assert.equal(response.statusCode, 301);
  assert.equal(response.headers.location.value, 'https://watchlamp.dev/orgs/o1/monitors');
});

test('redirects the staging app host to the staging apex', () => {
  const response = load()(event('APP.staging.watchlamp.dev', '/'));
  assert.equal(response.headers.location.value, 'https://staging.watchlamp.dev/');
});

test('keeps the query string, including repeated keys and bare flags', () => {
  const response = load()(
    event('app.watchlamp.dev', '/incidents', {
      page: { value: '2' },
      tag: { value: 'a', multiValue: [{ value: 'a' }, { value: 'b' }] },
      open: { value: '' },
    }),
  );
  assert.equal(response.headers.location.value, 'https://watchlamp.dev/incidents?page=2&tag=a&tag=b&open');
});

test('passes apex requests through unchanged', () => {
  const request = event('watchlamp.dev', '/index.html');
  assert.equal(load()(request), request.request);
});

test('passes requests without a Host header through unchanged', () => {
  const request = event(null, '/');
  assert.equal(load()(request), request.request);
});

test('avoids for...of, which the cloudfront-js-2.0 runtime rejects', () => {
  assert.doesNotMatch(SOURCE, /for\s*\([^)]*\sof\s/);
});
