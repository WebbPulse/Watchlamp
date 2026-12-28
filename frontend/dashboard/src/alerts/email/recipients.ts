/** The rules for an email channel's recipients, and how their state reads. */

import { ApiError, errorMessage, getErrorCode } from '@webbpulse/api-client';

import type { StatusGlyphProps } from '../../../../brand/StatusGlyph';
import { isSameAddress } from '../channels';
import type { RecipientState } from '../schemas';

/** The most recipients the API stores on one channel. */
export const MAX_RECIPIENTS = 20;

/** The longest address the API accepts. */
const MAX_ADDRESS_LENGTH = 254;

/** One plain address, as the API checks it. */
const ADDRESS_PATTERN =
  /^[^@\s<>,;"]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+$/;

/** The outcome of adding an address: the longer list, or why it was refused. */
export type AddedRecipient =
  | { readonly recipients: readonly string[]; readonly problem: null }
  | { readonly recipients: null; readonly problem: string };

/**
 * Adds an address to a channel's recipients.
 *
 * @param recipients - The recipients so far.
 * @param typed - The address as typed.
 * @returns The new list, or the sentence saying why the address is refused.
 */
export function addRecipient(
  recipients: readonly string[],
  typed: string
): AddedRecipient {
  const address = typed.trim();
  if (address.length > MAX_ADDRESS_LENGTH || !ADDRESS_PATTERN.test(address)) {
    return {
      recipients: null,
      problem: 'Enter one email address, such as oncall@example.com.',
    };
  }
  if (recipients.some((item) => isSameAddress(item, address))) {
    return { recipients: null, problem: `${address} is already a recipient.` };
  }
  if (recipients.length >= MAX_RECIPIENTS) {
    return {
      recipients: null,
      problem: `A channel can have ${String(MAX_RECIPIENTS)} recipients at most.`,
    };
  }
  return { recipients: [...recipients, address], problem: null };
}

/** How a recipient's state is drawn. */
export interface RecipientDisplay {
  /** The state in a word or two. */
  readonly label: string;
  /** The glyph and colour it is drawn with. */
  readonly glyph: StatusGlyphProps['status'];
  /** What the state means for alerts, or null when the label says it all. */
  readonly detail: string | null;
  /** Whether a confirmation email can be sent again. */
  readonly canResend: boolean;
}

/**
 * Describes a recipient's confirmation state.
 *
 * @param state - The state as the API returned it, or undefined for a
 *   recipient that is not saved yet.
 * @returns How to draw it.
 */
export function describeRecipient(
  state: RecipientState | undefined
): RecipientDisplay {
  if (state === undefined) {
    return {
      label: 'Not saved',
      glyph: 'unknown',
      detail: null,
      canResend: false,
    };
  }
  if (state.status === 'confirmed') {
    return { label: 'Confirmed', glyph: 'up', detail: null, canResend: false };
  }
  if (state.status === 'unsubscribed') {
    return {
      label: 'Unsubscribed',
      glyph: 'paused',
      detail: 'They unsubscribed from your alert email, so they get no alerts.',
      canResend: false,
    };
  }
  if (state.unconfirmed_reason === 'complaint') {
    return {
      label: 'Reported as spam',
      glyph: 'down',
      detail: 'They reported an email as spam, so no more can be sent to them.',
      canResend: false,
    };
  }
  if (state.unconfirmed_reason === 'bounce') {
    return {
      label: 'Bounced',
      glyph: 'down',
      detail:
        'Their mail server refused an email. They get no alerts until they confirm again.',
      canResend: true,
    };
  }
  return {
    label: 'Pending',
    glyph: 'degraded',
    detail: 'They get no alerts until they confirm.',
    canResend: true,
  };
}

/**
 * Says why a confirmation email was not sent again, and when to retry if the
 * API said.
 *
 * @param error - What the call threw.
 * @returns The sentence to show.
 */
export function explainFailedResend(error: unknown): string {
  const reason = errorMessage(
    error,
    'The confirmation email could not be sent. Try again.'
  );
  if (
    getErrorCode(error) !== 'RESEND_COOLDOWN' ||
    !(error instanceof ApiError) ||
    error.retryAfterSeconds === undefined
  ) {
    return reason;
  }
  const minutes = Math.max(1, Math.ceil(error.retryAfterSeconds / 60));
  return `${reason} Try again in ${minutes === 1 ? '1 minute' : `${String(minutes)} minutes`}.`;
}
