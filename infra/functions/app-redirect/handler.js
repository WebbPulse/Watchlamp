/**
 * Runs the app host redirect as a standalone viewer-request function.
 *
 * @param {object} event - The viewer-request event.
 * @returns {object} The redirect response or the request to forward.
 */
function handler(event) {
  return appHandler(event);
}
