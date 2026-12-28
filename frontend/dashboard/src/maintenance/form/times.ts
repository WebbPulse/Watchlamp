/**
 * Conversion between the API's UTC instants and the wall-clock values a
 * `datetime-local` input holds, in the viewer's timezone.
 */

/** Why an input's value names no instant. */
export type TimeProblem = 'missing' | 'skipped';

/** What an input's value resolves to. */
export type ResolvedTime =
  | { readonly iso: string; readonly problem: null }
  | { readonly iso: null; readonly problem: TimeProblem };

/**
 * Names the timezone the viewer's inputs are in.
 *
 * @returns The IANA name, such as `Europe/Paris`.
 */
export function viewerTimeZone(): string {
  return new Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/**
 * Writes an instant as a `datetime-local` value in the viewer's timezone.
 *
 * @param iso - The instant, as the API writes it.
 * @returns The value, such as `2027-01-05T22:30`.
 */
export function toLocalInput(iso: string): string {
  const at = new Date(iso);
  const pad = (value: number, width = 2) => String(value).padStart(width, '0');
  const day = [
    pad(at.getFullYear(), 4),
    pad(at.getMonth() + 1),
    pad(at.getDate()),
  ].join('-');
  return `${day}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
}

/**
 * Reads a `datetime-local` value as an instant. A wall-clock time the clocks
 * skip is refused rather than moved, and one that happens twice is the first.
 *
 * @param value - The input's value, in the viewer's timezone.
 * @returns The UTC instant, or why there is none.
 */
export function fromLocalInput(value: string): ResolvedTime {
  const at = new Date(value);
  if (value === '' || Number.isNaN(at.getTime())) {
    return { iso: null, problem: 'missing' };
  }
  const iso = at.toISOString();
  return toLocalInput(iso) === value.slice(0, 16)
    ? { iso, problem: null }
    : { iso: null, problem: 'skipped' };
}

/**
 * Reads an input that may still show a stored instant. An untouched input
 * keeps the instant exactly, since the input drops its seconds and cannot
 * tell the two passes of a repeated hour apart.
 *
 * @param value - The input's value.
 * @param stored - The instant the input was filled from, or null.
 * @returns The UTC instant, or why there is none.
 */
export function resolveTime(
  value: string,
  stored: string | null
): ResolvedTime {
  return stored !== null && toLocalInput(stored) === value
    ? { iso: stored, problem: null }
    : fromLocalInput(value);
}
