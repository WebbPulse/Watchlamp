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
  type RecipientState,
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
 * The cache key one channel is read under.
 *
 * @param source - Where the data comes from.
 * @param sinkId - The channel's id.
 * @returns The key.
 */
export function channelKey(source: DataSource, sinkId: string): QueryKey {
  return ['alert-channel', source, sinkId];
}

/**
 * The path of one channel's own page.
 *
 * @param sinkId - The channel's id.
 * @returns The path.
 */
export function channelPagePath(sinkId: string): string {
  return `${ALERTS_PATH}/${encodeURIComponent(sinkId)}`;
}

/**
 * The path of the page that adds a channel.
 *
 * @param type - The kind of channel.
 * @returns The path.
 */
export function newChannelPath(type: ChannelType): string {
  return `${ALERTS_PATH}/new/${type}`;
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
 * Caches a channel the API just returned: for its own page, and in the list in
 * place of the copy it held, or last when it is new.
 *
 * @param source - Where the data comes from.
 * @param channel - The channel as stored.
 */
export function cacheChannel(source: DataSource, channel: AlertChannel): void {
  setPolledQueryData<AlertChannel>(
    channelKey(source, channel.sink_id),
    () => channel
  );
  changeCachedList(source, (channels) =>
    channels.some((item) => item.sink_id === channel.sink_id)
      ? channels.map((item) =>
          item.sink_id === channel.sink_id ? channel : item
        )
      : [...channels, channel]
  );
}

/**
 * Whether two addresses name the same recipient.
 *
 * @param left - One address.
 * @param right - The other.
 * @returns True when they differ in letter case at most.
 */
export function isSameAddress(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

/**
 * Caches one recipient's new confirmation state on its channel.
 *
 * @param source - Where the data comes from.
 * @param channel - The channel the recipient belongs to.
 * @param state - The recipient's state as the API returned it.
 */
export function cacheRecipient(
  source: DataSource,
  channel: AlertChannel,
  state: RecipientState
): void {
  if ('recipient_status' in channel) {
    cacheChannel(source, {
      ...channel,
      recipient_status: channel.recipient_status.map((item) =>
        isSameAddress(item.address, state.address) ? state : item
      ),
    });
  }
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
  if (getErrorCode(error) === 'SINK_LIMIT_EXCEEDED') {
    return 'Your organization has as many alert channels as it can. Delete one to add another.';
  }
  return errorMessage(error, fallback);
}
