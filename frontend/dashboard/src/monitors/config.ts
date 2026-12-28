import type { Assertion, CheckConfig, StatusRange } from '../api/schemas';

/**
 * Writes a duration in milliseconds the way the dashboard shows it: whole
 * milliseconds below a second, seconds with at most one decimal above.
 *
 * @param ms - The duration in milliseconds.
 * @returns The duration, such as `850 ms` or `1.5 s`.
 */
export function formatMs(ms: number): string {
  if (ms < 1000) {
    return `${Math.round(ms).toString()} ms`;
  }
  const seconds = Math.round(ms / 100) / 10;
  return `${seconds.toString()} s`;
}

/**
 * Writes one expected status entry, a code or an inclusive range.
 *
 * @param entry - The code or range.
 * @returns The entry, such as `204` or `200–399`.
 */
function formatStatusEntry(entry: number | StatusRange): string {
  if (typeof entry === 'number') {
    return entry.toString();
  }
  if (entry.low === entry.high) {
    return entry.low.toString();
  }
  return `${entry.low.toString()}–${entry.high.toString()}`;
}

/**
 * Writes the statuses a check accepts.
 *
 * @param expected - The codes and ranges from the check configuration.
 * @returns The list, such as `200–399` or `200, 204`.
 */
export function formatExpectedStatus(
  expected: CheckConfig['expected_status']
): string {
  return expected.map(formatStatusEntry).join(', ');
}

/**
 * Describes the body assertion a check applies.
 *
 * @param assertion - The assertion, or null when the check has none.
 * @returns A sentence naming what the body must hold.
 */
export function describeAssertion(assertion: Assertion | null): string {
  if (assertion === null) {
    return 'None';
  }
  if (assertion.kind === 'keyword') {
    const verb =
      assertion.match === 'contains' ? 'contains' : 'does not contain';
    return `Body ${verb} “${assertion.keyword}”`;
  }
  if (assertion.equals === undefined) {
    return `JSON path ${assertion.path} exists`;
  }
  return `JSON path ${assertion.path} equals ${JSON.stringify(assertion.equals)}`;
}

/**
 * Lists the request headers a check sends, by name only. The API redacts
 * their values, and the dashboard never shows them.
 *
 * @param headers - The headers from the check configuration.
 * @returns The names, sorted, or `None`.
 */
export function describeHeaderNames(headers: CheckConfig['headers']): string {
  const names = Object.keys(headers).sort((a, b) => a.localeCompare(b));
  return names.length === 0 ? 'None' : names.join(', ');
}

/**
 * Describes how many failed checks in a row mark a monitor down.
 *
 * @param threshold - The monitor's failure threshold.
 * @returns A phrase such as `after 3 failed checks in a row`.
 */
export function describeThreshold(threshold: number): string {
  return threshold === 1
    ? 'after 1 failed check'
    : `after ${threshold.toString()} failed checks in a row`;
}
