/** The incidents list. */
export const INCIDENTS_PATH = '/incidents';

/** The page that declares an incident. */
export const NEW_INCIDENT_PATH = `${INCIDENTS_PATH}/new`;

/** The route of one incident's page. */
export const INCIDENT_PATH = `${INCIDENTS_PATH}/:incidentId`;

/**
 * The path of one incident's page.
 *
 * @param incidentId - The incident's ID.
 * @returns The path.
 */
export function incidentPath(incidentId: string): string {
  return `${INCIDENTS_PATH}/${encodeURIComponent(incidentId)}`;
}
