/** The typed client of the API's alert sink routes, which the dashboard calls channels. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ReadOptions } from '../api/client';
import {
  alertChannelSchema,
  alertSinkListSchema,
  recipientStateSchema,
  type AlertChannel,
  type AlertChannelList,
  type ChannelType,
  type RecipientState,
} from './schemas';

/** Every alert route the live client calls, checked against the OpenAPI document. */
export const ALERT_ROUTES = {
  listChannels: { method: 'get', path: '/v1/alert-sinks' },
  createChannel: { method: 'post', path: '/v1/alert-sinks' },
  getChannel: { method: 'get', path: '/v1/alert-sinks/{sink_id}' },
  updateChannel: { method: 'patch', path: '/v1/alert-sinks/{sink_id}' },
  deleteChannel: { method: 'delete', path: '/v1/alert-sinks/{sink_id}' },
  resendConfirmation: {
    method: 'post',
    path: '/v1/alert-sinks/{sink_id}/recipients/resend',
  },
} as const satisfies Record<string, ApiRoute>;

/** A channel's settings as they are sent, by field. */
export type ChannelConfig = Readonly<
  Record<string, string | readonly string[]>
>;

/** A channel to add. It receives alerts as soon as it is stored. */
export interface NewChannel {
  /** What the org calls it. */
  readonly name: string;
  /** Its kind, which cannot change later. */
  readonly type: ChannelType;
  /** Its settings, secrets included. */
  readonly config: ChannelConfig;
}

/** A change to a channel. What is left out keeps its stored value. */
export interface ChannelChange {
  /** The version the change was made against; the API refuses a stale one. */
  readonly version: number;
  /** Whether the channel receives alerts. */
  readonly enabled?: boolean;
  /** What the org calls the channel. */
  readonly name?: string;
  /** Every setting of the channel; a secret left out keeps its stored value. */
  readonly config?: ChannelConfig;
}

/** Everything the dashboard does with alert channels. */
export interface AlertsApi {
  /** Lists every channel, oldest first. */
  listChannels(options?: ReadOptions): Promise<AlertChannelList>;
  /** Adds a channel and returns it as stored. */
  createChannel(channel: NewChannel): Promise<AlertChannel>;
  /** Reads one channel. */
  getChannel(sinkId: string, options?: ReadOptions): Promise<AlertChannel>;
  /** Changes one channel and returns it as stored. */
  updateChannel(sinkId: string, change: ChannelChange): Promise<AlertChannel>;
  /** Deletes one channel. */
  deleteChannel(sinkId: string): Promise<void>;
  /** Mails one recipient of an email channel its confirmation link again. */
  resendConfirmation(sinkId: string, address: string): Promise<RecipientState>;
}

/**
 * Fills a channel's id into a route's path.
 *
 * @param route - The route, whose path names `{sink_id}`.
 * @param sinkId - The channel's id.
 * @returns The path to request.
 */
function channelPath(route: ApiRoute, sinkId: string): string {
  return route.path.replace('{sink_id}', encodeURIComponent(sinkId));
}

/**
 * Builds the client that reads and changes channels through the Watchlamp API.
 *
 * @param http - The HTTP client bound to the API origin and the session.
 * @returns The live client.
 */
export function createLiveAlertsApi(http: ApiClient): AlertsApi {
  return {
    async listChannels({ signal }: ReadOptions = {}) {
      const response = await http.get(ALERT_ROUTES.listChannels.path, {
        parse: alertSinkListSchema,
        ...(signal === undefined ? {} : { signal }),
      });
      return response.data;
    },
    async createChannel(channel) {
      const response = await http.post(
        ALERT_ROUTES.createChannel.path,
        channel,
        { parse: alertChannelSchema }
      );
      return response.data;
    },
    async getChannel(sinkId, { signal }: ReadOptions = {}) {
      const response = await http.get(
        channelPath(ALERT_ROUTES.getChannel, sinkId),
        {
          parse: alertChannelSchema,
          ...(signal === undefined ? {} : { signal }),
        }
      );
      return response.data;
    },
    async updateChannel(sinkId, change) {
      const response = await http.patch(
        channelPath(ALERT_ROUTES.updateChannel, sinkId),
        change,
        { parse: alertChannelSchema }
      );
      return response.data;
    },
    async deleteChannel(sinkId) {
      await http.delete(channelPath(ALERT_ROUTES.deleteChannel, sinkId));
    },
    async resendConfirmation(sinkId, address) {
      const response = await http.post(
        channelPath(ALERT_ROUTES.resendConfirmation, sinkId),
        { address },
        { parse: recipientStateSchema }
      );
      return response.data;
    },
  };
}
