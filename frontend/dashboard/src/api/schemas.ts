/**
 * Schemas for the Watchlamp API responses the dashboard reads, mirroring the
 * components of `backend/openapi.json`. Every response is parsed through one
 * of these at the client boundary, and `openapi-contract.test.ts` fails when
 * a schema drifts from the committed OpenAPI document.
 */

import { z } from 'zod';

/** An inclusive range of acceptable HTTP status codes. */
export const statusRangeSchema = z.object({
  low: z.number().int(),
  high: z.number().int(),
});

/** Passes when the response body contains the keyword, case-sensitively. */
export const keywordAssertionSchema = z.object({
  kind: z.literal('keyword').default('keyword'),
  keyword: z.string(),
});

/** Passes when a JSON path exists in the body and, if `equals` is set, matches it. */
export const jsonPathAssertionSchema = z.object({
  kind: z.literal('json_path').default('json_path'),
  path: z.string(),
  equals: z.json().optional(),
});

/** The HTTP methods a check can send. */
export const httpMethodSchema = z.enum([
  'GET',
  'HEAD',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'OPTIONS',
]);

/** One HTTP check: the request to send and what counts as healthy. */
export const checkConfigSchema = z.object({
  method: httpMethodSchema.default('GET'),
  url: z.string(),
  headers: z.record(z.string(), z.string()).default({}),
  body: z.string().nullable().default(null),
  timeout_ms: z.number().int().default(10_000),
  expected_status: z
    .array(z.union([z.number().int(), statusRangeSchema]))
    .default([{ low: 200, high: 399 }]),
  assertion: z
    .discriminatedUnion('kind', [
      keywordAssertionSchema,
      jsonPathAssertionSchema,
    ])
    .nullable()
    .default(null),
  follow_redirects: z.boolean().default(false),
  max_latency_ms: z.number().int().nullable().default(null),
});

/** The states the API stores for a monitor. */
export const monitorStateSchema = z.enum([
  'pending',
  'up',
  'down',
  'degraded',
  'paused',
]);

/** A stored monitor, as every read returns it once its secrets are redacted. */
export const monitorSchema = z.object({
  monitor_id: z.string(),
  org_id: z.string(),
  name: z.string(),
  type: z.literal('http'),
  check: checkConfigSchema,
  interval_s: z.literal([30, 60, 180, 300]),
  threshold: z.number().int(),
  state: monitorStateSchema,
  consecutive_failures: z.number().int(),
  shard_id: z.string().nullable(),
  paused: z.boolean(),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
  last_checked_at: z.string().nullable().optional(),
  last_outcome: z.enum(['up', 'down', 'degraded']).nullable().optional(),
  last_response_ms: z.number().int().nonnegative().nullable().optional(),
});

/**
 * One page of monitors and the cursor for the next. The API reports `total`
 * on the first page only; `total_is_lower_bound` marks a count that stopped
 * at its budget.
 */
export const monitorPageSchema = z.object({
  items: z.array(monitorSchema),
  next_cursor: z.string().nullable().optional(),
  total: z.number().int().nonnegative().nullable().optional(),
  total_is_lower_bound: z.boolean().optional(),
});

/** An inclusive range of acceptable HTTP status codes. */
export type StatusRange = z.infer<typeof statusRangeSchema>;
/** A check's body assertion. */
export type Assertion = NonNullable<
  z.infer<typeof checkConfigSchema>['assertion']
>;
/** An HTTP method a check can send. */
export type HttpMethod = z.infer<typeof httpMethodSchema>;
/** One HTTP check. */
export type CheckConfig = z.infer<typeof checkConfigSchema>;
/** A state the API stores for a monitor. */
export type MonitorState = z.infer<typeof monitorStateSchema>;
/** A stored monitor. */
export type Monitor = z.infer<typeof monitorSchema>;
/** One page of monitors. */
export type MonitorPage = z.infer<typeof monitorPageSchema>;
