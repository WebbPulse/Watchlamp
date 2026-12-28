/**
 * Checking a custom domain as typed, by the API's own rule.
 */

/** The longest hostname DNS allows. */
const MAX_HOSTNAME_LENGTH = 253;

const LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const TOP_LABEL = /^[a-z][a-z0-9-]*[a-z0-9]$|^xn--[a-z0-9-]+$/;

/**
 * Normalizes a hostname as the API stores it.
 *
 * @param typed - The hostname as typed.
 * @returns The hostname, or null when it is not a full domain name.
 */
export function parseHostname(typed: string): string | null {
  const host = typed.trim().toLowerCase().replace(/\.$/, '');
  const labels = host.split('.');
  const isValid =
    host.length <= MAX_HOSTNAME_LENGTH &&
    labels.length >= 2 &&
    labels.every((label) => LABEL.test(label)) &&
    TOP_LABEL.test(labels.at(-1) ?? '');
  return isValid ? host : null;
}
