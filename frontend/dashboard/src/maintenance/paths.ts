/** The maintenance section's landing page. */
export const MAINTENANCE_PATH = '/maintenance';

/** The form that schedules a window. */
export const NEW_MAINTENANCE_PATH = '/maintenance/new';

/** The route pattern of the form that edits a window. */
export const EDIT_MAINTENANCE_PATH = '/maintenance/:maintenanceId/edit';

/**
 * The path that edits one window.
 *
 * @param maintenanceId - The window's ID.
 * @returns The path.
 */
export function editMaintenancePath(maintenanceId: string): string {
  return `/maintenance/${encodeURIComponent(maintenanceId)}/edit`;
}
