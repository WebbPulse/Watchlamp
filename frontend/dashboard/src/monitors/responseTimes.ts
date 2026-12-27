/** One check's response time, as a history endpoint would report it. */
export interface ResponseTimePoint {
  /** When the check ran, as an ISO timestamp. */
  readonly at: string;
  /** How long the response took, in milliseconds. */
  readonly latencyMs: number;
  /** Whether the check passed. */
  readonly passed: boolean;
}

/** The summary figures a reader gets before the full table. */
export interface ResponseTimeSummary {
  /** The fastest response. */
  readonly min: number;
  /** The median response. */
  readonly median: number;
  /** The slowest response. */
  readonly max: number;
}

/**
 * Summarises response times by their fastest, median and slowest values.
 *
 * @param points - The checks.
 * @returns The summary, or null when there are no checks.
 */
export function summariseResponseTimes(
  points: readonly ResponseTimePoint[]
): ResponseTimeSummary | null {
  const sorted = points.map((point) => point.latencyMs).sort((a, b) => a - b);
  const count = sorted.length;
  if (count === 0) {
    return null;
  }
  const middle = Math.floor(count / 2);
  const median =
    count % 2 === 1
      ? sorted[middle]!
      : (sorted[middle - 1]! + sorted[middle]!) / 2;
  return { min: sorted[0]!, median, max: sorted[count - 1]! };
}
