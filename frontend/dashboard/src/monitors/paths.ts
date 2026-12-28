/** The route pattern of a monitor's full check history. */
export const MONITOR_CHECKS_PATH = '/monitors/:monitorId/checks';

/**
 * The path of a monitor's detail page.
 *
 * @param monitorId - The monitor's ID.
 * @returns The path.
 */
export function monitorPath(monitorId: string): string {
  return `/monitors/${encodeURIComponent(monitorId)}`;
}

/**
 * The path of a monitor's full check history.
 *
 * @param monitorId - The monitor's ID.
 * @returns The path.
 */
export function monitorChecksPath(monitorId: string): string {
  return `${monitorPath(monitorId)}/checks`;
}
