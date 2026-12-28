/**
 * Schemas for the maintenance routes, mirroring the components of
 * `backend/openapi.json` and checked against it by `openapi-contract.test.ts`.
 */

import { z } from 'zod';

/** A stored maintenance window, as every read returns it. */
export const maintenanceWindowSchema = z.object({
  maintenance_id: z.string(),
  org_id: z.string(),
  title: z.string(),
  description: z.string(),
  starts_at: z.string(),
  ends_at: z.string(),
  components: z.array(z.string()),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
});

/** One page of maintenance windows. */
export const maintenancePageSchema = z.object({
  items: z.array(maintenanceWindowSchema),
  next_cursor: z.string().nullable().optional(),
  total: z.number().int().nonnegative().nullable().optional(),
  total_is_lower_bound: z.boolean().optional(),
});

/** The body that schedules a window. */
export const maintenanceCreateSchema = z.object({
  title: z.string(),
  description: z.string().default(''),
  starts_at: z.string(),
  ends_at: z.string(),
  components: z.array(z.string()),
});

/** The body that changes a window; a field left out is kept. */
export const maintenanceUpdateSchema = z.object({
  version: z.number().int(),
  title: z.string().optional(),
  description: z.string().optional(),
  starts_at: z.string().optional(),
  ends_at: z.string().optional(),
  components: z.array(z.string()).optional(),
});

/** A stored maintenance window. */
export type MaintenanceWindow = z.infer<typeof maintenanceWindowSchema>;
/** One page of maintenance windows. */
export type MaintenancePage = z.infer<typeof maintenancePageSchema>;
/** The body that schedules a window. */
export type MaintenanceCreate = z.infer<typeof maintenanceCreateSchema>;
/** The body that changes a window. */
export type MaintenanceUpdate = z.infer<typeof maintenanceUpdateSchema>;
