/** What the API accepts for a Standupless channel, checked before sending. */

/** The shortest integration key the API accepts. */
const MIN_KEY_LENGTH = 16;

/** The longest integration key the API accepts. */
const MAX_KEY_LENGTH = 512;

/**
 * Says what is wrong with an integration key. Whether Standupless accepts it
 * is only known when an alert is sent.
 *
 * @param typed - The key as typed.
 * @returns The sentence to show, or null when it is fine.
 */
export function checkIntegrationKey(typed: string): string | null {
  const value = typed.trim();
  if (value === '') {
    return 'Enter the integration key.';
  }
  if (/\s/u.test(value)) {
    return 'Remove the spaces inside the key.';
  }
  return value.length < MIN_KEY_LENGTH || value.length > MAX_KEY_LENGTH
    ? `Enter the whole key: ${String(MIN_KEY_LENGTH)} to ${String(MAX_KEY_LENGTH)} characters.`
    : null;
}
