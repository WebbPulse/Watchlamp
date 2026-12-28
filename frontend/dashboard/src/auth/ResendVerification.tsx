import {
  useAuthClient,
  useEmailVerificationResend,
} from '@webbpulse/auth/react';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';

import {
  ACCOUNT_MESSAGES,
  describeAccountError,
  describeEmailRefusal,
} from './accountMessages';

/** Props for {@link ResendVerification}. */
export interface ResendVerificationProps {
  /** The address to send to, when known. Without one the form asks for it. */
  readonly email?: string;
}

/** How the last resend went. */
interface ResendResult {
  /** Whether the request was accepted. */
  readonly accepted: boolean;
  /** The sentence to show. */
  readonly message: string;
}

/**
 * Asks for another verification link. The API answers the same whether or not
 * the address has an account, and so does the sentence shown here.
 *
 * @param props - The address, when the page already knows it.
 * @returns The form.
 */
export function ResendVerification({ email }: ResendVerificationProps) {
  const client = useAuthClient();
  const { send, sending, remaining } = useEmailVerificationResend({ client });
  const [typed, setTyped] = useState('');
  const [result, setResult] = useState<ResendResult | null>(null);

  /**
   * Requests the link and records how it went.
   *
   * @param event - The form submission.
   */
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    send(email ?? typed.trim()).then(
      (outcome) => {
        if (outcome !== null) {
          setResult(
            outcome.ok
              ? { accepted: true, message: ACCOUNT_MESSAGES.linkSent }
              : { accepted: false, message: describeEmailRefusal(outcome) }
          );
        }
      },
      (error: unknown) => {
        setResult({ accepted: false, message: describeAccountError(error) });
      }
    );
  };

  return (
    <form className="wl-sign-in-form" onSubmit={submit}>
      {result === null ? null : (
        <p
          className={
            result.accepted ? 'wl-sign-in-notice' : 'wl-sign-in-problem'
          }
          role={result.accepted ? 'status' : 'alert'}
        >
          {result.message}
        </p>
      )}
      {email === undefined ? (
        <Field label="Email">
          {(control) => (
            <Input
              {...control}
              name="email"
              type="email"
              autoComplete="email"
              required
              value={typed}
              onChange={(event) => {
                setTyped(event.target.value);
              }}
            />
          )}
        </Field>
      ) : null}
      <Button type="submit" loading={sending} disabled={remaining > 0}>
        {remaining > 0
          ? `Send again in ${String(remaining)}s`
          : 'Send a new link'}
      </Button>
    </form>
  );
}
