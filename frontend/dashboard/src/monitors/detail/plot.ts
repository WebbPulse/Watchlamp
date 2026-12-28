/** The geometry of the response time chart. */

/** The height of the plot's drawing box; its width is the number of days. */
export const VIEW_HEIGHT = 100;

/**
 * Draws one line, broken wherever a day has no value. A day alone between two
 * gaps becomes a dot through the stroke's round cap.
 *
 * @param values - The value of each day, null for a gap.
 * @param top - The top of the axis.
 * @returns The SVG path.
 */
export function linePath(
  values: readonly (number | null)[],
  top: number
): string {
  return values
    .map((value, index) => {
      if (value === null) {
        return '';
      }
      const x = index + 0.5;
      const y = (VIEW_HEIGHT * (1 - value / top)).toFixed(2);
      const startsLine = (values[index - 1] ?? null) === null;
      return startsLine ? `M${String(x)},${y}h0` : `L${String(x)},${y}`;
    })
    .join('');
}

/**
 * Finds a round number at or above the slowest response for the top of the
 * axis: 1, 2 or 5 times a power of ten.
 *
 * @param ms - The slowest response.
 * @returns The top of the axis.
 */
export function axisTop(ms: number): number {
  const power = 10 ** Math.floor(Math.log10(Math.max(ms, 10)));
  const step = [1, 2, 5].find((factor) => factor * power >= ms) ?? 10;
  return step * power;
}

/**
 * Finds the newest value of a line, where its label sits.
 *
 * @param values - The value of each day, null for a gap.
 * @returns The value, or 0 when every day is a gap.
 */
export function latestValue(values: readonly (number | null)[]): number {
  return values.reduce<number>((latest, value) => value ?? latest, 0);
}
