/** What the alert pages share: their path, their cached list and their wording. */

import { ApiError, errorMessage, getErrorCode } from '@webbpulse/api-client';
import {
  invalidateQueries,
  setPolledQueryData,
  type QueryKey,
} from '@webbpulse/api-client/react';

import type { DataSource } from '../config';
import {
  alertSinkListSchema,
  type AlertChannel,
  type AlertChannelList,
  type ChannelType,
} from './schemas';

/** The alert channels page's path. */
export const ALERTS_PATH = '/alerts';

/** What each kind of channel is called. */
export const CHANNEL_LABELS: Readonly<Record<ChannelType, string>> = {
  email: 'Email',
  webhook: 'Webhook',
  standupless: 'Standupless',
  linear: 'Linear',
};

/**
 * The cache key the channel list is read under.
 *
 * @param source - Where the data comes from.
 * @returns The key.
 */
export function channelListKey(source: DataSource): QueryKey {
  return ['alert-channels', source];
}

/**
 * Applies a change to the cached channel list, if it has been read.
 *
 * @param source - Where the data comes from.
 * @param change - Computes the new channels from the ones the list holds.
 */
function changeCachedList(
  source: DataSource,
  change: (channels: readonly AlertChannel[]) => AlertChannel[]
): void {
  setPolledQueryData<AlertChannelList>(channelListKey(source), (previous) => {
    const list = alertSinkListSchema.safeParse(previous);
    return list.success ? { items: change(list.data.items) } : undefined;
  });
}

/**
 * Puts a channel the API just returned in the cached list, in place of the
 * copy it held.
 *
 * @param source - Where the data comes from.
 * @param channel - The channel as stored.
 */
export function cacheChannel(source: DataSource, channel: AlertChannel): void {
  changeCachedList(source, (channels) =>
    channels.map((item) => (item.sink_id === channel.sink_id ? channel : item))
  );
}

/**
 * Drops a deleted channel from the cached list.
 *
 * @param source - Where the data comes from.
 * @param sinkId - The deleted channel's id.
 */
export function uncacheChannel(source: DataSource, sinkId: string): void {
  changeCachedList(source, (channels) =>
    channels.filter((item) => item.sink_id !== sinkId)
  );
}

/**
 * Whether the API says the channel no longer exists.
 *
 * @param error - What the call threw.
 * @returns True for a 404.
 */
export function isGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/**
 * Says why a change to a listed channel failed, and rereads the list when the
 * failure means the copy on screen is out of date.
 *
 * @param source - Where the data comes from.
 * @param error - What the call threw.
 * @param fallback - The sentence for an error with no message of its own.
 * @returns The sentence to show.
 */
export function explainFailedChange(
  source: DataSource,
  error: unknown,
  fallback: string
): string {
  if (getErrorCode(error) === 'VERSION_CONFLICT') {
    invalidateQueries(channelListKey(source));
    return 'This channel was changed somewhere else. The latest version is shown now; try again.';
  }
  if (isGone(error)) {
    invalidateQueries(channelListKey(source));
    return 'This channel no longer exists.';
  }
  return errorMessage(error, fallback);
}
