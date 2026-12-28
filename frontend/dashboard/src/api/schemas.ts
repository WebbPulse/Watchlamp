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

/**
 * Passes when the response body contains the keyword, case-sensitively, or
 * when it does not if `match` says so.
 */
export const keywordAssertionSchema = z.object({
  kind: z.literal('keyword').default('keyword'),
  keyword: z.string(),
  match: z.enum(['contains', 'not_contains']).default('contains'),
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

/** One monitor shown on a status page, under its public name. */
export const pageComponentSchema = z.object({
  monitor_id: z.string(),
  name: z.string(),
  group: z.string().nullable().default(null),
});

/** How a status page looks to its visitors. */
export const pageThemeSchema = z.object({
  mode: z.enum(['light', 'dark', 'auto']).default('auto'),
  accent_color: z.string().default('#2563eb'),
});

/** A stored status page, as every read returns it. */
export const statusPageSchema = z.object({
  page_id: z.string(),
  org_id: z.string(),
  slug: z.string(),
  title: z.string(),
  components: z.array(pageComponentSchema),
  theme: pageThemeSchema,
  custom_domain: z.string().nullable(),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
});

/** A DNS record a tenant publishes. */
export const dnsRecordSchema = z.object({
  name: z.string(),
  type: z.string(),
  value: z.string(),
});

/** How far a status page's custom domain is from serving it. */
export const customDomainStatusSchema = z.object({
  state: z.enum(['pending_dns', 'validating', 'active', 'failed']),
  reason: z.string().nullable(),
  target: dnsRecordSchema,
  validation_record: dnsRecordSchema.nullable(),
});

/**
 * One status page read on its own. Its custom domain status is null without
 * a custom domain, and also when the domain could not be checked.
 */
export const statusPageDetailSchema = statusPageSchema.extend({
  custom_domain_status: customDomainStatusSchema.nullable(),
});

/** One page of status pages, with the total on the first page only. */
export const statusPageListSchema = z.object({
  items: z.array(statusPageSchema),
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
/** One monitor shown on a status page. */
export type PageComponent = z.infer<typeof pageComponentSchema>;
/** A stored status page. */
export type StatusPage = z.infer<typeof statusPageSchema>;
/** A DNS record a tenant publishes. */
export type DnsRecord = z.infer<typeof dnsRecordSchema>;
/** How far a custom domain is from serving its page. */
export type CustomDomainStatus = z.infer<typeof customDomainStatusSchema>;
/** One status page with the state of its custom domain. */
export type StatusPageDetail = z.infer<typeof statusPageDetailSchema>;
/** One page of status pages. */
export type StatusPageList = z.infer<typeof statusPageListSchema>;
