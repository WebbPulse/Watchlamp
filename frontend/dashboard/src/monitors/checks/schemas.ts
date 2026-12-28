/** Schemas of the check results and daily uptime the API serves for a monitor. */

import { z } from 'zod';

/** What a check found. */
export const checkOutcomeSchema = z.enum(['up', 'down', 'degraded']);

/** What a check found. */
export type CheckOutcome = z.infer<typeof checkOutcomeSchema>;

/** Why a check failed. */
export const checkErrorKindSchema = z.enum([
  'timeout',
  'dns',
  'connect',
  'tls',
  'ssrf_blocked',
  'assertion_failed',
  'status_mismatch',
  'too_large',
]);

/** Why a check failed. */
export type CheckErrorKind = z.infer<typeof checkErrorKindSchema>;

/** A phase's time in milliseconds, null or absent when it was not observed. */
const phaseSchema = z.number().nullable().optional();

/** The phases of a check's final request. */
export const checkTimingsSchema = z.object({
  dns_ms: phaseSchema,
  connect_ms: phaseSchema,
  tls_ms: phaseSchema,
  ttfb_ms: phaseSchema,
});

/** The phases of a check's final request. */
export type CheckTimings = z.infer<typeof checkTimingsSchema>;

/** One stored check. */
export const checkResultSchema = z.object({
  checked_at: z.string(),
  region: z.string(),
  role: z.enum(['primary', 'confirmation']),
  outcome: checkOutcomeSchema,
  status_code: z.number().int().nullable(),
  latency_ms: z.number(),
  timings: checkTimingsSchema,
  error_kind: checkErrorKindSchema.nullable(),
  in_maintenance: z.boolean(),
});

/** One stored check. */
export type CheckResult = z.infer<typeof checkResultSchema>;

/**
 * One page of checks, newest first. A filtered page may be short or empty and
 * still carry the cursor of the next. The total comes on the first page only.
 */
export const checkResultPageSchema = z.object({
  items: z.array(checkResultSchema),
  next_cursor: z.string().nullable().optional(),
  total: z.number().int().nonnegative().nullable().optional(),
  total_is_lower_bound: z.boolean().optional(),
});

/** One page of checks. */
export type CheckResultPage = z.infer<typeof checkResultPageSchema>;

/** One UTC day of a monitor's scheduled checks, outside maintenance. */
export const dailyUptimeSchema = z.object({
  day: z.string(),
  partial: z.boolean(),
  checks: z.number().int(),
  failures: z.number().int(),
  uptime: z.number().nullable(),
  response_samples: z.number().int(),
  response_p50_ms: z.number().nullable(),
  response_p95_ms: z.number().nullable(),
});

/** One UTC day of a monitor's scheduled checks. */
export type DailyUptime = z.infer<typeof dailyUptimeSchema>;

/** A monitor's days, oldest first and ending with today. */
export const monitorUptimeSchema = z.object({
  days: z.array(dailyUptimeSchema),
});

/** A monitor's days, oldest first and ending with today. */
export type MonitorUptime = z.infer<typeof monitorUptimeSchema>;
