import { usePolledQuery } from '@webbpulse/api-client/react';
import { useRef } from 'react';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { channelListKey } from '../channels';
import { AddChannelMenu } from './AddChannelMenu';
import { ChannelRow } from './ChannelRow';

/** How often the page rereads the channels, in milliseconds. */
const CHANNELS_POLL_MS = 60_000;

/**
 * The page's body: loading, error, empty, or every channel. Deleting a channel
 * moves focus here, since the button that had it goes away with the row.
 *
 * @returns The channel list.
 */
function ChannelList() {
  const { alerts, source } = useWatchlampApi();
  const listRef = useRef<HTMLDivElement>(null);
  const { data, error, refetch } = usePolledQuery(
    ({ signal }) => alerts.listChannels({ signal }),
    { queryKey: channelListKey(source), intervalMs: CHANNELS_POLL_MS }
  );

  if (data === null) {
    return error === null ? (
      <LoadingState label="Loading alert channels" rows={4} />
    ) : (
      <ErrorState
        error={error}
        fallback="The alert channels could not be loaded."
        onRetry={() => {
          void refetch();
        }}
      />
    );
  }

  const count = data.items.length;
  return (
    <div
      ref={listRef}
      className="wl-list wl-channel-region"
      role="group"
      aria-label="Channels"
      tabIndex={-1}
    >
      {count === 0 ? (
        <EmptyMessage
          title="No alert channels yet"
          message="Until there is a channel, nobody is told when a monitor goes down."
          action={<AddChannelMenu />}
        />
      ) : (
        <>
          <p
            className="wl-list-count"
            data-testid="channel-count"
            aria-live="polite"
          >
            {count === 1 ? '1 channel' : `${String(count)} channels`}
          </p>
          <ul className="wl-group-list">
            {data.items.map((channel) => (
              <ChannelRow
                key={channel.sink_id}
                channel={channel}
                onDeleted={() => {
                  listRef.current?.focus();
                }}
              />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/**
 * The alerts page: every channel alerts go to, with its state.
 *
 * @returns The page.
 */
export function AlertChannelsPage() {
  return (
    <section className="wl-page" data-testid="page-alerts">
      <PageHeader
        title="Alerts"
        description="Where Watchlamp sends alerts. Every channel that is on receives every alert, from every monitor."
        aside={<AddChannelMenu />}
      />
      <ChannelList />
    </section>
  );
}
