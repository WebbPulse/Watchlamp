/**
 * Schemas for the alert channel responses the dashboard reads, which the API
 * calls alert sinks. `../api/openapi-contract.test.ts` fails when one drifts
 * from the committed OpenAPI document.
 */

import { z } from 'zod';

/** The kinds of channel the API can deliver alerts through. */
export const channelTypeSchema = z.enum([
  'email',
  'webhook',
  'standupless',
  'linear',
]);

/** Whether an email recipient has agreed to receive alerts, and why not. */
export const recipientStateSchema = z.object({
  address: z.string(),
  status: z.enum(['pending', 'confirmed', 'unsubscribed']),
  last_sent_at: z.string().nullable().optional(),
  unconfirmed_reason: z.enum(['bounce', 'complaint']).nullable().optional(),
  unconfirmed_at: z.string().nullable().optional(),
});

/**
 * A stored channel. Its secrets are never in `config`; `secrets_set` only
 * names the ones that hold a value.
 */
export const alertSinkSchema = z.object({
  sink_id: z.string(),
  org_id: z.string(),
  name: z.string(),
  type: channelTypeSchema,
  enabled: z.boolean(),
  config: z.record(z.string(), z.json()),
  secrets_set: z.array(z.string()),
  disabled_reason: z.string().nullable().optional(),
  version: z.number().int(),
  created_at: z.string(),
  updated_at: z.string(),
});

/** An email channel, which also carries each recipient's confirmation state. */
export const emailAlertSinkSchema = alertSinkSchema.extend({
  recipient_status: z.array(recipientStateSchema),
});

/** Any channel, as every read and write returns it. */
export const alertChannelSchema = z.union([
  emailAlertSinkSchema,
  alertSinkSchema,
]);

/** Every channel of the org, oldest first. */
export const alertSinkListSchema = z.object({
  items: z.array(alertChannelSchema),
});

/** A kind of channel. */
export type ChannelType = z.infer<typeof channelTypeSchema>;
/** An email recipient's confirmation state. */
export type RecipientState = z.infer<typeof recipientStateSchema>;
/** Any channel. */
export type AlertChannel = z.infer<typeof alertChannelSchema>;
/** Every channel of the org. */
export type AlertChannelList = z.infer<typeof alertSinkListSchema>;
