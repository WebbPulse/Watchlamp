import { getErrorCode } from '@webbpulse/api-client';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { Button, Field, Input } from '@webbpulse/ui';
import { useRef, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import type { ChannelConfig } from '../api';
import {
  ALERTS_PATH,
  cacheChannel,
  channelKey,
  channelListKey,
  channelPagePath,
  explainFailedChange,
} from '../channels';
import type { AlertChannel, ChannelType } from '../schemas';

/** The longest name the API stores. */
const MAX_NAME_LENGTH = 100;

/** Props every kind of channel's form takes. */
export interface ChannelFormProps {
  /** The channel being edited, as last read, or null to add one. */
  readonly channel: AlertChannel | null;
  /** Rereads the channel and starts the form over from it. */
  readonly onReload?: () => Promise<void>;
}

/** What a form's own fields hold when it is submitted. */
export type CollectedConfig =
  | {
      /** The fields are complete. */
      readonly isValid: true;
      /** The settings to send, or undefined to keep the stored ones. */
      readonly config: ChannelConfig | undefined;
    }
  | {
      /** A field has an error, which the form now shows. */
      readonly isValid: false;
    };

/** Props for {@link ChannelForm}. */
export interface ChannelFormShellProps extends ChannelFormProps {
  /** The kind of channel. */
  readonly type: ChannelType;
  /** Checks the form's own fields, shows their errors, and reads them. */
  readonly collect: () => CollectedConfig;
  /** Runs once an edited channel is stored. */
  readonly onSaved?: (channel: AlertChannel) => void;
  /** The form's own fields. */
  readonly children: ReactNode;
}

/** Where a save stands. */
type SaveState =
  | { readonly kind: 'idle' | 'saving' | 'saved' | 'conflict' }
  | { readonly kind: 'failed'; readonly message: string };

/**
 * What every kind of channel's form shares: the name, the save button and how
 * a save ends. It saves against the version it was opened with, so it never
 * overwrites a change made elsewhere.
 *
 * @param props - The channel, its kind, its fields and how to read them.
 * @returns The form.
 */
export function ChannelForm({
  type,
  channel,
  collect,
  onSaved,
  onReload,
  children,
}: ChannelFormShellProps) {
  const { alerts, source } = useWatchlampApi();
  const navigate = useNavigate();
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(channel?.name ?? '');
  const [nameError, setNameError] = useState<string | null>(null);
  const [version, setVersion] = useState(channel?.version ?? 0);
  const [save, setSave] = useState<SaveState>({ kind: 'idle' });
  const isStale =
    save.kind === 'conflict' || (channel !== null && channel.version > version);

  /**
   * Stores the channel, then opens a new one's page or stays on an edited
   * one's.
   *
   * @param config - The settings to send, or undefined to keep them.
   */
  async function store(config: ChannelConfig | undefined): Promise<void> {
    setSave({ kind: 'saving' });
    try {
      if (channel === null) {
        const added = await alerts.createChannel({
          name: name.trim(),
          type,
          config: config ?? {},
        });
        cacheChannel(source, added);
        await navigate(channelPagePath(added.sink_id), { replace: true });
        return;
      }
      const saved = await alerts.updateChannel(channel.sink_id, {
        version,
        name: name.trim(),
        ...(config === undefined ? {} : { config }),
      });
      setVersion(saved.version);
      cacheChannel(source, saved);
      onSaved?.(saved);
      setSave({ kind: 'saved' });
    } catch (error) {
      if (channel !== null && getErrorCode(error) === 'VERSION_CONFLICT') {
        invalidateQueries(channelKey(source, channel.sink_id));
        invalidateQueries(channelListKey(source));
        setSave({ kind: 'conflict' });
        return;
      }
      setSave({
        kind: 'failed',
        message: explainFailedChange(
          source,
          error,
          'The channel could not be saved. Try again.'
        ),
      });
    }
  }

  /** Checks every field, then stores the channel if they are all complete. */
  function submit(): void {
    if (save.kind === 'saving') {
      return;
    }
    const collected = collect();
    if (name.trim() === '') {
      setNameError('Give the channel a name.');
      setSave({ kind: 'idle' });
      nameRef.current?.focus();
      return;
    }
    if (!collected.isValid) {
      setSave({ kind: 'idle' });
      return;
    }
    void store(collected.config);
  }

  return (
    <form
      className="wl-channel-form"
      aria-label="Channel"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {isStale ? (
        <div role="alert" className="wl-channel-reason wl-channel-stale">
          <span>
            This channel was changed somewhere else. Load the latest version
            before you save; what you typed here is dropped.
          </span>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => {
              void onReload?.();
            }}
          >
            Load latest version
          </Button>
        </div>
      ) : null}
      <Field label="Name" required error={nameError}>
        {(control) => (
          <Input
            {...control}
            ref={nameRef}
            value={name}
            maxLength={MAX_NAME_LENGTH}
            autoComplete="off"
            onChange={(event) => {
              setName(event.target.value);
              setNameError(null);
            }}
          />
        )}
      </Field>
      {children}
      {save.kind === 'failed' ? (
        <p role="alert" className="wl-channel-reason wl-break">
          {save.message}
        </p>
      ) : null}
      <div className="wl-channel-form-actions">
        <Button type="submit" loading={save.kind === 'saving'}>
          {channel === null ? 'Add channel' : 'Save changes'}
        </Button>
        <Link to={ALERTS_PATH}>
          {channel === null ? 'Cancel' : 'All alert channels'}
        </Link>
        <span role="status" className="wl-channel-note">
          {save.kind === 'saved' ? 'Changes saved.' : ''}
        </span>
      </div>
    </form>
  );
}
