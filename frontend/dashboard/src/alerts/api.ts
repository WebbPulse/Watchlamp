/** The typed client of the API's alert sink routes, which the dashboard calls channels. */

import type { ApiClient } from '@webbpulse/api-client';

import type { ApiRoute, ReadOptions } from '../api/client';
import {
  alertChannelSchema,
  alertSinkListSchema,
  type AlertChannel,
  type AlertChannelList,
} from './schemas';

/** Every alert route the live client calls, checked against the OpenAPI document. */
export const ALERT_ROUTES = {
  listChannels: { method: 'get', path: '/v1/alert-sinks' },
  updateChannel: { method: 'patch', path: '/v1/alert-sinks/{sink_id}' },
  deleteChannel: { method: 'delete', path: '/v1/alert-sinks/{sink_id}' },
} as const satisfies Record<string, ApiRoute>;

/** A change to a channel. What is left out keeps its stored value. */
export interface ChannelChange {
  /** The version the change was made against; the API refuses a stale one. */
  readonly version: number;
  /** Whether the channel receives alerts. */
  readonly enabled?: boolean;
}

/** Everything the dashboard does with alert channels. */
export interface AlertsApi {
  /** Lists every channel, oldest first. */
  listChannels(options?: ReadOptions): Promise<AlertChannelList>;
  /** Changes one channel and returns it as stored. */
  updateChannel(sinkId: string, change: ChannelChange): Promise<AlertChannel>;
  /** Deletes one channel. */
  deleteChannel(sinkId: string): Promise<void>;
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
  };
}
