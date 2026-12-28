/** Checks a monitor's URL the way the API vets it. */

/** The longest URL the API takes. */
export const MAX_URL_LENGTH = 2083;

/** The hostname endings that never name a public host. */
const LOCAL_SUFFIXES = ['.localhost', '.local', '.internal', '.home.arpa'];

/**
 * Whether the API lets a check use a port: 80, 443 or 1024 and up.
 *
 * @param port - The port as the URL parser gives it, empty for the default.
 * @returns True when it is allowed.
 */
function isAllowedPort(port: string): boolean {
  const number = Number(port);
  return port === '' || number === 80 || number === 443 || number >= 1024;
}

/**
 * Whether a hostname can only name something local. Addresses are left for
 * the API to judge.
 *
 * @param hostname - The hostname as the URL parser gives it.
 * @returns True for a single label or a reserved local suffix.
 */
function isLocalHostname(hostname: string): boolean {
  if (hostname.startsWith('[')) {
    return false;
  }
  const host = hostname.replace(/\.$/, '');
  return (
    !host.includes('.') ||
    LOCAL_SUFFIXES.some((suffix) => host.endsWith(suffix))
  );
}

/**
 * Whether two URLs differ in scheme, host or port, which is when the API stops
 * keeping stored header values. A URL that cannot be read yet has not moved.
 *
 * @param from - The URL the stored values are sent to.
 * @param to - The URL as it is typed.
 * @returns True when the stored values would go somewhere else.
 */
export function hasNewOrigin(from: string, to: string): boolean {
  return (
    URL.canParse(from) &&
    URL.canParse(to) &&
    new URL(from).origin !== new URL(to).origin
  );
}

/**
 * Finds what is wrong with a target URL.
 *
 * @param value - The URL, trimmed.
 * @returns The message to show, or null when the API should take it.
 */
export function checkTarget(value: string): string | null {
  if (value === '') {
    return 'Enter the URL to check.';
  }
  if (!/^https?:\/\//i.test(value) || !URL.canParse(value)) {
    return 'Enter a full URL starting with https:// or http://.';
  }
  if (value.length > MAX_URL_LENGTH) {
    return `Use at most ${MAX_URL_LENGTH.toLocaleString('en')} characters.`;
  }
  const url = new URL(value);
  if (url.username !== '' || url.password !== '') {
    return 'Remove the username and password from the URL.';
  }
  if (!isAllowedPort(url.port)) {
    return 'Use port 80, 443, or 1024 and up.';
  }
  if (isLocalHostname(url.hostname)) {
    return 'Use a hostname that is reachable from the internet.';
  }
  return null;
}
