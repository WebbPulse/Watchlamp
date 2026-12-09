import cf from 'cloudfront';

const kvs = cf.kvs();

const PAGE_ID = /^[0-9A-HJKMNP-TV-Z]{26}$/;
const HOSTNAME = /^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$/;
const STATUS_DOCUMENT = '/status.json';

/**
 * Reduces a Host header to the bare, lower-cased hostname used as the KeyValueStore key.
 *
 * @param {string} raw - The Host header as the viewer sent it.
 * @returns {string | null} The hostname, or null when it is not a valid one.
 */
function normalizeHost(raw) {
  const host = raw.trim().toLowerCase().replace(/:\d+$/, '').replace(/\.$/, '');
  return HOSTNAME.test(host) ? host : null;
}

/**
 * Builds the response returned for any host or path that names no status page.
 *
 * @returns {object} A 404 response that caches briefly.
 */
function notFound() {
  return {
    statusCode: 404,
    statusDescription: 'Not Found',
    headers: { 'cache-control': { value: 'public, max-age=60' } },
  };
}

/**
 * Looks up the status page a hostname is mapped to.
 *
 * @param {string} host - The normalized hostname.
 * @returns {Promise<string | null>} The page id, or null when the host is unknown or the value is malformed.
 */
async function pageFor(host) {
  try {
    const pageId = await kvs.get(host);
    return PAGE_ID.test(pageId) ? pageId : null;
  } catch (error) {
    return null;
  }
}

/**
 * Routes a viewer request to the status page its Host header is mapped to.
 *
 * `/status.json` is rewritten to the page's own document under `/pages/<page_id>/`; every other
 * path serves the shared static bundle, with `/` mapped to `/index.html`. Requests for `/pages/`
 * directly, from unknown hosts, or when the lookup fails are answered with a 404 so one tenant's
 * document is never reachable from another tenant's hostname.
 *
 * @param {object} event - The CloudFront viewer-request event.
 * @returns {Promise<object>} The rewritten request, or a 404 response.
 */
async function handler(event) {
  const request = event.request;
  const header = request.headers.host;
  const host = header ? normalizeHost(header.value) : null;
  if (host === null || request.uri.startsWith('/pages/')) {
    return notFound();
  }
  const pageId = await pageFor(host);
  if (pageId === null) {
    return notFound();
  }
  if (request.uri === STATUS_DOCUMENT) {
    request.uri = `/pages/${pageId}${STATUS_DOCUMENT}`;
  } else if (request.uri === '/') {
    request.uri = '/index.html';
  }
  return request;
}
