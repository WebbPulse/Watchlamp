/** What the API accepts for a webhook, checked before anything is sent. */

/** The longest URL the API stores. */
const MAX_URL_LENGTH = 2048;

/** The shortest signing secret the API accepts. */
export const MIN_SECRET_LENGTH = 16;

/** The longest signing secret the API accepts. */
export const MAX_SECRET_LENGTH = 256;

/**
 * Says what is wrong with a webhook URL. The API also refuses one that does
 * not lead to a public address, which only it can tell.
 *
 * @param typed - The URL as typed.
 * @returns The sentence to show, or null when it is fine.
 */
export function checkWebhookUrl(typed: string): string | null {
  const value = typed.trim();
  if (value === '') {
    return 'Enter the URL to send alerts to.';
  }
  const url = URL.parse(value);
  if (url?.protocol !== 'https:') {
    return 'Enter a full URL that starts with https://.';
  }
  if (url.username !== '' || url.password !== '') {
    return 'Leave the user name and password out of the URL.';
  }
  return value.length > MAX_URL_LENGTH
    ? `Use a URL of ${String(MAX_URL_LENGTH)} characters at most.`
    : null;
}

/**
 * Says what is wrong with a signing secret.
 *
 * @param typed - The secret as typed.
 * @returns The sentence to show, or null when it is fine.
 */
export function checkSigningSecret(typed: string): string | null {
  if (typed !== typed.trim()) {
    return 'Remove the spaces at the start or end.';
  }
  const { length } = Array.from(typed);
  return length < MIN_SECRET_LENGTH || length > MAX_SECRET_LENGTH
    ? `Use ${String(MIN_SECRET_LENGTH)} to ${String(MAX_SECRET_LENGTH)} characters.`
    : null;
}
