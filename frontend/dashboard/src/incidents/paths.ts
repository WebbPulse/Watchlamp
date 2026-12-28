/** The incidents list. */
export const INCIDENTS_PATH = '/incidents';

/**
 * The path of one incident's page.
 *
 * @param incidentId - The incident's ID.
 * @returns The path.
 */
export function incidentPath(incidentId: string): string {
  return `${INCIDENTS_PATH}/${encodeURIComponent(incidentId)}`;
}
