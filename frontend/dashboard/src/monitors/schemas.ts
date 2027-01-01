/**
 * Schemas for what the dashboard writes to a monitor, mirroring the
 * components of `backend/openapi.json` and checked against it by
 * `openapi-contract.test.ts`.
 */

import { z } from 'zod';

import { checkConfigSchema, monitorSchema } from '../api/schemas';

/** The body that creates a monitor. */
export const monitorCreateSchema = z.object({
  name: z.string(),
  type: monitorSchema.shape.type.default('http'),
  check: checkConfigSchema,
  interval_s: monitorSchema.shape.interval_s.default(300),
  threshold: z.number().int().default(2),
  paused: z.boolean().default(false),
});

/**
 * The body that changes a monitor; a field left out is kept. `check` replaces
 * the whole check, where a header sent as the redaction marker keeps its
 * stored value and a header left out is removed.
 */
export const monitorUpdateSchema = z.object({
  version: z.number().int(),
  name: z.string().optional(),
  check: checkConfigSchema.optional(),
  interval_s: monitorSchema.shape.interval_s.optional(),
  threshold: z.number().int().optional(),
  paused: z.boolean().optional(),
});

/** The body that creates a monitor, where a defaulted field may be left out. */
export type MonitorCreate = z.input<typeof monitorCreateSchema>;
/** The body that changes a monitor. */
export type MonitorUpdate = z.input<typeof monitorUpdateSchema>;
