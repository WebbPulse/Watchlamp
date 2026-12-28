/** The form that creates a monitor. */
export const NEW_MONITOR_PATH = '/monitors/new';

/** The route pattern of the form that edits a monitor. */
export const EDIT_MONITOR_PATH = '/monitors/:monitorId/edit';

/** The route pattern of a monitor's full check history. */
export const MONITOR_CHECKS_PATH = '/monitors/:monitorId/checks';

/**
 * The path of one monitor's own page.
 *
 * @param monitorId - The monitor's ID.
 * @returns The path.
 */
export function monitorPath(monitorId: string): string {
  return `/monitors/${encodeURIComponent(monitorId)}`;
}

/**
 * The path that edits one monitor.
 *
 * @param monitorId - The monitor's ID.
 * @returns The path.
 */
export function editMonitorPath(monitorId: string): string {
  return `${monitorPath(monitorId)}/edit`;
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
