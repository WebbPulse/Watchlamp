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

/** One update posted on an incident; its body is sanitized Markdown. */
export const incidentUpdateSchema = z.object({
  update_id: z.string(),
  incident_id: z.string(),
  org_id: z.string(),
  status: z.enum(['investigating', 'identified', 'monitoring', 'resolved']),
  body: z.string(),
  posted_at: z.string(),
});

/** One page of an incident's updates, newest first. */
export const incidentUpdatePageSchema = z.object({
  items: z.array(incidentUpdateSchema),
  next_cursor: z.string().nullable().default(null),
  total: z.number().int().nullable().default(null),
  total_is_lower_bound: z.boolean().default(false),
});

/** A posted update, with the incident as it stands after it. */
export const postedUpdateSchema = incidentUpdateSchema.extend({
  incident: incidentSchema,
});

/** The body that posts an update against the version last read. */
export const incidentUpdateCreateSchema = z.object({
  status: z.enum(['investigating', 'identified', 'monitoring', 'resolved']),
  body: z.string(),
  version: z.number().int(),
});

/** The body that declares a manual incident with its first update. */
export const incidentCreateSchema = z.object({
  title: z.string(),
  severity: z.enum(['critical', 'error', 'warning', 'info']).default('error'),
  status: z
    .enum(['investigating', 'identified', 'monitoring'])
    .default('investigating'),
  body: z.string(),
  components: z.array(z.string()).optional(),
});

/** An incident. */
export type Incident = z.infer<typeof incidentSchema>;
/** How bad an incident is. */
export type IncidentSeverity = Incident['severity'];
/** How far along an incident is. */
export type IncidentStatus = Incident['status'];
/** One page of incidents. */
export type IncidentPage = z.infer<typeof incidentPageSchema>;
/** One update posted on an incident. */
export type IncidentUpdate = z.infer<typeof incidentUpdateSchema>;
/** One page of an incident's updates. */
export type IncidentUpdatePage = z.infer<typeof incidentUpdatePageSchema>;
/** A posted update, with the incident after it. */
export type PostedUpdate = z.infer<typeof postedUpdateSchema>;
/** The body that posts an update. */
export type IncidentUpdateCreate = z.infer<typeof incidentUpdateCreateSchema>;
/** The body that declares a manual incident. */
export type IncidentCreate = z.infer<typeof incidentCreateSchema>;
