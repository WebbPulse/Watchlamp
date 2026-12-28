import { Button, Field, Input } from '@webbpulse/ui';
import { useRef, useState } from 'react';
import { z } from 'zod';

import { useWatchlampApi } from '../../api/context';
import { cacheRecipient, isSameAddress } from '../channels';
import type { AlertChannel } from '../schemas';
import {
  ChannelForm,
  type ChannelFormProps,
  type CollectedConfig,
} from '../shared/ChannelForm';
import { RecipientRow } from './RecipientRow';
import { addRecipient, explainFailedResend } from './recipients';

/** An email channel's stored settings. */
const emailConfigSchema = z.object({ recipients: z.array(z.string()) });

/**
 * Reads the recipients a channel stores.
 *
 * @param channel - The channel, or null for a new one.
 * @returns The addresses.
 */
function storedRecipients(channel: AlertChannel | null): readonly string[] {
  const config = emailConfigSchema.safeParse(channel?.config);
  return config.success ? config.data.recipients : [];
}

/** How the last resend ended. */
interface ResendOutcome {
  /** Whether the email went out. */
  readonly isSent: boolean;
  /** The sentence to show. */
  readonly message: string;
}

/**
 * The form that adds or edits an email channel: its name and its recipients,
 * each with its confirmation state.
 *
 * @param props - The channel, or null to add one, and how to reload it.
 * @returns The form.
 */
export function EmailChannelForm({ channel, onReload }: ChannelFormProps) {
  const { alerts, source } = useWatchlampApi();
  const inputRef = useRef<HTMLInputElement>(null);
  const [recipients, setRecipients] = useState(() => storedRecipients(channel));
  const [typed, setTyped] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [resending, setResending] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<ResendOutcome | null>(null);
  const states =
    channel !== null && 'recipient_status' in channel
      ? channel.recipient_status
      : [];

  /**
   * Adds the typed address to the list, or says why it cannot be.
   *
   * @returns The recipients with it, or null when it was refused.
   */
  function addTyped(): readonly string[] | null {
    const added = addRecipient(recipients, typed);
    setProblem(added.problem);
    if (added.recipients === null) {
      inputRef.current?.focus();
      return null;
    }
    setRecipients(added.recipients);
    setTyped('');
    return added.recipients;
  }

  /**
   * Reads the recipients to save, counting an address still in the box.
   *
   * @returns The settings, or that a field has an error.
   */
  function collect(): CollectedConfig {
    if (typed.trim() !== '') {
      const added = addTyped();
      return added === null
        ? { isValid: false }
        : { isValid: true, config: { recipients: added } };
    }
    if (recipients.length === 0) {
      setProblem('Add at least one recipient.');
      inputRef.current?.focus();
      return { isValid: false };
    }
    setProblem(null);
    return { isValid: true, config: { recipients } };
  }

  /**
   * Sends one recipient's confirmation email again.
   *
   * @param target - The stored channel.
   * @param address - The recipient.
   */
  async function resend(target: AlertChannel, address: string): Promise<void> {
    setResending(address);
    setOutcome(null);
    try {
      const state = await alerts.resendConfirmation(target.sink_id, address);
      cacheRecipient(source, target, state);
      setOutcome({
        isSent: true,
        message: `Confirmation email sent to ${address}.`,
      });
    } catch (error) {
      setOutcome({ isSent: false, message: explainFailedResend(error) });
    } finally {
      setResending(null);
    }
  }

  return (
    <ChannelForm
      type="email"
      channel={channel}
      collect={collect}
      onSaved={(saved) => {
        setRecipients(storedRecipients(saved));
      }}
      {...(onReload === undefined ? {} : { onReload })}
    >
      <fieldset className="wl-recipients">
        <Field
          label="Add a recipient"
          error={problem}
          hint={
            channel?.enabled === false
              ? 'This channel is off. New recipients are asked to confirm once it is turned on.'
              : 'Each new recipient is emailed a link when you save. They get alerts once they confirm.'
          }
        >
          {(control) => (
            <div className="wl-recipient-add">
              <Input
                {...control}
                ref={inputRef}
                type="email"
                value={typed}
                autoComplete="off"
                onChange={(event) => {
                  setTyped(event.target.value);
                  setProblem(null);
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && typed.trim() !== '') {
                    event.preventDefault();
                    addTyped();
                  }
                }}
              />
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  addTyped();
                }}
              >
                Add
              </Button>
            </div>
          )}
        </Field>
        {recipients.length === 0 ? null : (
          <ul className="wl-recipient-list" aria-label="Recipients">
            {recipients.map((address) => (
              <RecipientRow
                key={address}
                address={address}
                state={states.find((state) =>
                  isSameAddress(state.address, address)
                )}
                isResending={resending === address}
                onResend={() => {
                  if (channel !== null && resending === null) {
                    void resend(channel, address);
                  }
                }}
                onRemove={() => {
                  setRecipients(recipients.filter((item) => item !== address));
                  setProblem(null);
                  inputRef.current?.focus();
                }}
              />
            ))}
          </ul>
        )}
        <p role="status" className="wl-channel-note">
          {outcome?.isSent === true ? outcome.message : ''}
        </p>
        {outcome?.isSent === false ? (
          <p role="alert" className="wl-channel-reason">
            {outcome.message}
          </p>
        ) : null}
      </fieldset>
    </ChannelForm>
  );
}
