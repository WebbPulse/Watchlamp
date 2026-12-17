const REDIRECT_PREFIX = 'app.';

/**
 * Rebuilds the query string CloudFront parsed into an object, keeping every value of repeated keys.
 *
 * @param {Record<string, { value: string, multiValue?: { value: string }[] }>} querystring - The parsed query string.
 * @returns {string} The query string with its leading question mark, or an empty string when there is none.
 */
function serializeQuery(querystring) {
  const parts = [];
  const keys = Object.keys(querystring || {});
  for (let k = 0; k < keys.length; k++) {
    const key = keys[k];
    const entry = querystring[key];
    const values = entry.multiValue ? entry.multiValue.map((item) => item.value) : [entry.value];
    for (let v = 0; v < values.length; v++) {
      parts.push(values[v] === '' ? key : `${key}=${values[v]}`);
    }
  }
  return parts.length > 0 ? `?${parts.join('&')}` : '';
}

/**
 * Sends a request for app.<domain> to the same path on <domain>, and passes every other request through.
 *
 * @param {{ request: { uri: string, headers: Record<string, { value: string }>, querystring?: object } }} event - The viewer-request event.
 * @returns {object} A 301 response for the app host, otherwise the unchanged request.
 */
function appHandler(event) {
  const request = event.request;
  const header = request.headers.host;
  const host = header ? header.value.toLowerCase() : '';
  if (!host.startsWith(REDIRECT_PREFIX)) {
    return request;
  }
  const target = `https://${host.slice(REDIRECT_PREFIX.length)}${request.uri}${serializeQuery(request.querystring)}`;
  return {
    statusCode: 301,
    statusDescription: 'Moved Permanently',
    headers: {
      location: { value: target },
      'cache-control': { value: 'public, max-age=3600' },
    },
  };
}
