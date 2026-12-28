import { RelativeTime } from '@webbpulse/app-shell/time';
import { Button } from '@webbpulse/ui';

import { StatusGlyph } from '../../../../brand/StatusGlyph';
import type { RecipientState } from '../schemas';
import { describeRecipient } from './recipients';

/** Props for {@link RecipientRow}. */
export interface RecipientRowProps {
  /** The recipient's address. */
  readonly address: string;
  /** Its confirmation state, or undefined while it is not saved. */
  readonly state: RecipientState | undefined;
  /** Whether its confirmation email is being sent again. */
  readonly isResending: boolean;
  /** Sends its confirmation email again. */
  readonly onResend: () => void;
  /** Takes it off the list. */
  readonly onRemove: () => void;
}

/**
 * One recipient: the address, whether it confirmed, and its controls.
 *
 * @param props - The recipient, its state and the handlers.
 * @returns The list item.
 */
export function RecipientRow({
  address,
  state,
  isResending,
  onResend,
  onRemove,
}: RecipientRowProps) {
  const { label, glyph, detail, canResend } = describeRecipient(state);
  const lastSentAt = canResend ? (state?.last_sent_at ?? null) : null;
  return (
    <li className="wl-recipient">
      <div className="wl-recipient-text">
        <span className="wl-break">{address}</span>
        {detail === null ? null : (
          <span className="wl-channel-note">
            {detail}
            {lastSentAt === null ? null : (
              <>
                {' '}
                Last asked <RelativeTime value={lastSentAt} />.
              </>
            )}
          </span>
        )}
      </div>
      <span className="wl-state" data-state={glyph}>
        <StatusGlyph status={glyph} />
        {label}
      </span>
      {canResend ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          loading={isResending}
          aria-label={`Resend confirmation to ${address}`}
          onClick={onResend}
        >
          Resend
        </Button>
      ) : null}
      <Button
        type="button"
        variant="ghost"
        size="sm"
        aria-label={`Remove ${address}`}
        onClick={onRemove}
      >
        Remove
      </Button>
    </li>
  );
}
