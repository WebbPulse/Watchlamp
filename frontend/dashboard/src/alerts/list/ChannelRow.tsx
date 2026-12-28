import { ConfirmDialog, Button, Switch } from '@webbpulse/ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { StatusGlyph } from '../../../../brand/StatusGlyph';
import { useWatchlampApi } from '../../api/context';
import { CHANNEL_FORMS } from '../channel/forms';
import {
  cacheChannel,
  CHANNEL_LABELS,
  channelPagePath,
  explainFailedChange,
  isGone,
  uncacheChannel,
} from '../channels';
import type { AlertChannel } from '../schemas';

/**
 * Says what kind of channel it is, and for email how many recipients agreed to
 * receive alerts, since the others get none.
 *
 * @param channel - The channel.
 * @returns The line under the channel's name.
 */
function describeKind(channel: AlertChannel): string {
  const label = CHANNEL_LABELS[channel.type];
  if (!('recipient_status' in channel)) {
    return label;
  }
  const confirmed = channel.recipient_status.filter(
    ({ status }) => status === 'confirmed'
  ).length;
  return `${label}, ${String(confirmed)} of ${String(channel.recipient_status.length)} confirmed`;
}

/** Props for {@link ChannelRow}. */
export interface ChannelRowProps {
  /** The channel drawn. */
  readonly channel: AlertChannel;
  /** Runs once the channel is deleted, before its row goes away. */
  readonly onDeleted: () => void;
}

/**
 * One channel: its name and kind, whether it receives alerts, the switch that
 * changes that, and delete behind a confirmation. A channel Watchlamp turned
 * off says why.
 *
 * @param props - The channel and the delete handler.
 * @returns The list item.
 */
export function ChannelRow({ channel, onDeleted }: ChannelRowProps) {
  const { alerts, source } = useWatchlampApi();
  const [requested, setRequested] = useState<boolean | null>(null);
  const [toggleProblem, setToggleProblem] = useState<string | null>(null);
  const [deleteProblem, setDeleteProblem] = useState<string | null>(null);
  const isOn = requested ?? channel.enabled;
  const stoppedBecause = channel.enabled
    ? null
    : (channel.disabled_reason ?? null);

  /**
   * Turns the channel on or off and shows what the API stored.
   *
   * @param enabled - Whether it should receive alerts.
   */
  async function toggle(enabled: boolean): Promise<void> {
    setRequested(enabled);
    setToggleProblem(null);
    try {
      cacheChannel(
        source,
        await alerts.updateChannel(channel.sink_id, {
          version: channel.version,
          enabled,
        })
      );
    } catch (error) {
      setToggleProblem(
        explainFailedChange(
          source,
          error,
          `${channel.name} could not be turned ${enabled ? 'on' : 'off'}. Try again.`
        )
      );
    } finally {
      setRequested(null);
    }
  }

  /**
   * Deletes the channel. One that is already gone counts as deleted.
   *
   * @throws The API's error, which keeps the confirmation open.
   */
  async function remove(): Promise<void> {
    setDeleteProblem(null);
    try {
      await alerts.deleteChannel(channel.sink_id);
    } catch (error) {
      if (!isGone(error)) {
        setDeleteProblem(
          explainFailedChange(
            source,
            error,
            `${channel.name} could not be deleted. Try again.`
          )
        );
        throw error;
      }
    }
    onDeleted();
    uncacheChannel(source, channel.sink_id);
  }

  return (
    <li className="wl-channel" data-stopped={stoppedBecause !== null}>
      <div className="wl-channel-text">
        <span className="wl-channel-name wl-break">
          {CHANNEL_FORMS[channel.type] === undefined ? (
            channel.name
          ) : (
            <Link to={channelPagePath(channel.sink_id)}>{channel.name}</Link>
          )}
        </span>
        <span className="wl-channel-type">{describeKind(channel)}</span>
      </div>
      <span
        className="wl-state"
        data-state={stoppedBecause !== null ? 'down' : isOn ? 'up' : 'paused'}
      >
        <StatusGlyph
          status={stoppedBecause !== null ? 'down' : isOn ? 'up' : 'paused'}
        />
        {stoppedBecause !== null ? 'Stopped' : isOn ? 'On' : 'Off'}
      </span>
      <div className="wl-channel-tools">
        <Switch
          aria-label={`Send alerts to ${channel.name}`}
          checked={isOn}
          disabled={requested !== null}
          onCheckedChange={(enabled) => {
            void toggle(enabled);
          }}
        />
        <ConfirmDialog
          trigger={
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Delete ${channel.name}`}
            >
              Delete
            </Button>
          }
          title={`Delete ${channel.name}?`}
          variant="destructive"
          confirmLabel="Delete channel"
          loadingLabel="Deleting"
          error={deleteProblem}
          onOpenChange={() => {
            setDeleteProblem(null);
          }}
          onConfirm={remove}
        >
          Alerts stop going to this channel right away. This cannot be undone.
        </ConfirmDialog>
      </div>
      {stoppedBecause === null ? null : (
        <p className="wl-channel-reason wl-break">
          <strong>Watchlamp turned this channel off</strong> because a delivery
          failed: {stoppedBecause}. Fix the cause, then turn it back on.
        </p>
      )}
      {toggleProblem === null ? null : (
        <p role="alert" className="wl-channel-reason">
          {toggleProblem}
        </p>
      )}
    </li>
  );
}
