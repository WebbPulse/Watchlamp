import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const SOURCE = readFileSync(new URL('./index.js', import.meta.url), 'utf8').replace(
  /^import cf from 'cloudfront';$/m,
  '',
);
const PAGE = '01JEXAMPXE0000000000000000';
const OTHER = '01JZTHER000000000000000000';

/**
 * Loads the function with a fake KeyValueStore holding the given entries.
 *
 * @param {Record<string, string>} entries - Hostname to page id.
 * @param {{ failing?: boolean }} options - Whether every lookup should fail as an outage would.
 * @returns {(event: object) => Promise<object>} The function's handler.
 */
function load(entries, { failing = false } = {}) {
  const kvs = {
    get: async (key) => {
      if (failing) {
        throw new Error('KeyValueStore unavailable');
      }
      if (!Object.hasOwn(entries, key)) {
        throw new Error(`Key ${key} not found`);
      }
      return entries[key];
    },
  };
  const context = vm.createContext({ cf: { kvs: () => kvs } });
  return vm.runInContext(`${SOURCE}\nhandler;`, context);
}

/**
 * Builds a viewer-request event.
 *
 * @param {string | null} host - The Host header, or null to omit it.
 * @param {string} uri - The request path.
 * @returns {object} The event.
 */
function viewer(host, uri) {
  const headers = host === null ? {} : { host: { value: host } };
  return { request: { method: 'GET', uri, headers, querystring: {}, cookies: {} } };
}

const handler = load({
  'acme.status.watchlamp.com': PAGE,
  'status.acme.com': OTHER,
  'broken.status.watchlamp.com': '../../etc',
});

test('the status document is served from the host page', async () => {
  const result = await handler(viewer('acme.status.watchlamp.com', '/status.json'));
  assert.equal(result.uri, `/pages/${PAGE}/status.json`);
});

test('a custom domain resolves to its own page', async () => {
  const result = await handler(viewer('status.acme.com', '/status.json'));
  assert.equal(result.uri, `/pages/${OTHER}/status.json`);
});

test('the host is lower-cased and stripped of port and trailing dot', async () => {
  const result = await handler(viewer('Status.ACME.com.:443', '/status.json'));
  assert.equal(result.uri, `/pages/${OTHER}/status.json`);
});

test('the root path serves the bundle index', async () => {
  const result = await handler(viewer('status.acme.com', '/'));
  assert.equal(result.uri, '/index.html');
});

test('bundle assets pass through unchanged', async () => {
  const result = await handler(viewer('status.acme.com', '/assets/index-abc.js'));
  assert.equal(result.uri, '/assets/index-abc.js');
});

test('page documents cannot be requested directly', async () => {
  const result = await handler(viewer('status.acme.com', `/pages/${PAGE}/status.json`));
  assert.equal(result.statusCode, 404);
});

test('an unknown host is not found', async () => {
  const result = await handler(viewer('nobody.status.watchlamp.com', '/status.json'));
  assert.equal(result.statusCode, 404);
});

test('a missing or malformed host is not found', async () => {
  for (const host of [null, '', 'localhost', 'bad_host.example.com', '-acme.example.com']) {
    const result = await handler(viewer(host, '/status.json'));
    assert.equal(result.statusCode, 404, String(host));
  }
});

test('a malformed page id in the store is not followed', async () => {
  const result = await handler(viewer('broken.status.watchlamp.com', '/status.json'));
  assert.equal(result.statusCode, 404);
});

test('a failing lookup is not found rather than an error', async () => {
  const failing = load({}, { failing: true });
  const result = await failing(viewer('status.acme.com', '/status.json'));
  assert.equal(result.statusCode, 404);
});
