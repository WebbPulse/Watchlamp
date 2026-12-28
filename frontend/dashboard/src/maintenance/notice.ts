/** What one maintenance page tells the next through the router's state. */

import { useLocation } from 'react-router-dom';
import { z } from 'zod';

/** The router state a notice travels in. */
const noticeStateSchema = z.object({
  maintenanceNotice: z.enum(['scheduled', 'cancelled']),
});

/** What just happened to a window. */
export type MaintenanceNotice = z.infer<
  typeof noticeStateSchema
>['maintenanceNotice'];

/**
 * Wraps a notice as router state.
 *
 * @param notice - What just happened.
 * @returns The state to navigate with.
 */
export function noticeState(
  notice: MaintenanceNotice
): z.infer<typeof noticeStateSchema> {
  return { maintenanceNotice: notice };
}

/**
 * Reads the notice the previous page left, if any.
 *
 * @returns The notice, or null.
 */
export function useMaintenanceNotice(): MaintenanceNotice | null {
  const parsed = noticeStateSchema.safeParse(useLocation().state);
  return parsed.success ? parsed.data.maintenanceNotice : null;
}
