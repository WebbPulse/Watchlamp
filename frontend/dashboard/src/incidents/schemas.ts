/**
 * Schemas for the incident routes, mirroring the components of
 * `backend/openapi.json` and checked against it by `openapi-contract.test.ts`.
 */

import { z } from 'zod';

/** An incident as every read returns it. */
export const incidentSchema = z.object({
  incident_id: z.string(),
  org_id: z.string(),
  source: z.enum(['monitor', 'manual']),
  monitor_id: z.string().nullable(),
  dedup_key: z.string(),
  title: z.string(),
  severity: z.enum(['critical', 'error', 'warning', 'info']),
  status: z.enum(['investigating', 'identified', 'monitoring', 'resolved']),
  components: z.array(z.string()),
  started_at: z.string(),
  resolved_at: z.string().nullable(),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
});

/** One page of incidents, newest first. */
export const incidentPageSchema = z.object({
  items: z.array(incidentSchema),
  next_cursor: z.string().nullable().default(null),
  total: z.number().int().nullable().default(null),
  total_is_lower_bound: z.boolean().default(false),
});

/** An incident. */
export type Incident = z.infer<typeof incidentSchema>;
/** How bad an incident is. */
export type IncidentSeverity = Incident['severity'];
/** How far along an incident is. */
export type IncidentStatus = Incident['status'];
/** One page of incidents. */
export type IncidentPage = z.infer<typeof incidentPageSchema>;
