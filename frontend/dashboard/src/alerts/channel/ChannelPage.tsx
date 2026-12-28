import { usePolledQuery } from '@webbpulse/api-client/react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { ALERTS_PATH, CHANNEL_LABELS, channelKey, isGone } from '../channels';
import { CHANNEL_FORMS } from './forms';

/** How often the page rereads the channel, in milliseconds. */
const CHANNEL_POLL_MS = 30_000;

/** Props for {@link ChannelDetail}. */
interface ChannelDetailProps {
  /** The channel's id, from the route. */
  readonly sinkId: string;
}

/**
 * Reads one channel and shows the form that changes it.
 *
 * @param props - The channel's id.
 * @returns The channel, or its loading, missing or error state.
 */
function ChannelDetail({ sinkId }: ChannelDetailProps) {
  const { alerts, source } = useWatchlampApi();
  const [formRound, setFormRound] = useState(0);
  const { data, error, refetch } = usePolledQuery(
    ({ signal }) => alerts.getChannel(sinkId, { signal }),
    { queryKey: channelKey(source, sinkId), intervalMs: CHANNEL_POLL_MS }
  );

  if (isGone(error)) {
    return (
      <EmptyMessage
        title="Channel not found"
        message="It may have been deleted, or the link may be wrong."
        action={<Link to={ALERTS_PATH}>All alert channels</Link>}
      />
    );
  }
  if (data === null) {
    return error === null ? (
      <LoadingState label="Loading channel" rows={4} />
    ) : (
      <ErrorState
        error={error}
        fallback="This channel could not be loaded."
        onRetry={() => {
          void refetch();
        }}
      />
    );
  }

  const Form = CHANNEL_FORMS[data.type];
  return (
    <>
      <PageHeader
        eyebrow={<Link to={ALERTS_PATH}>Alerts</Link>}
        title={data.name}
        description={`${CHANNEL_LABELS[data.type]} channel`}
      />
      <div className="wl-card wl-detail-card wl-channel-card">
        {Form === undefined ? (
          <p className="wl-channel-note">
            {CHANNEL_LABELS[data.type]} channels cannot be edited here. The
            Alerts page can turn this one on or off, or delete it.
          </p>
        ) : (
          <Form
            key={formRound}
            channel={data}
            onReload={async () => {
              await refetch();
              setFormRound((round) => round + 1);
            }}
          />
        )}
      </div>
    </>
  );
}

/**
 * One channel's own page.
 *
 * @returns The page.
 */
export function ChannelPage() {
  const { sinkId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-channel">
      <ChannelDetail key={sinkId} sinkId={sinkId} />
    </section>
  );
}
