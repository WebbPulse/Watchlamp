import { useAuthClient } from '@webbpulse/auth/react';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';

import type { DataSource } from '../config';
import {
  ACCOUNT_MESSAGES,
  describeAccountError,
  describeEmailRefusal,
} from './accountMessages';
import { SIGN_IN_PATH } from './paths';
import { SignedOutPage } from './SignedOutPage';

/** Props for {@link ForgotPasswordPage}. */
export interface ForgotPasswordPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * Where a visitor asks for a password reset link. The API answers the same
 * whether or not the address has an account, and so does this page.
 *
 * @param props - The data source and the API origin.
 * @returns The page.
 */
export function ForgotPasswordPage({
  source,
  apiBaseUrl,
}: ForgotPasswordPageProps) {
  const [isRequested, setIsRequested] = useState(false);
  return (
    <SignedOutPage
      source={source}
      apiBaseUrl={apiBaseUrl}
      testId="page-forgot-password"
      title={isRequested ? 'Check your email' : 'Reset your password'}
    >
      {isRequested ? (
        <div className="wl-account">
          <p role="status">{ACCOUNT_MESSAGES.resetRequested}</p>
          <Button
            variant="secondary"
            onClick={() => {
              setIsRequested(false);
            }}
          >
            Ask for another link
          </Button>
        </div>
      ) : (
        <ForgotPasswordForm
          onRequested={() => {
            setIsRequested(true);
          }}
        />
      )}
      <div className="wl-account">
        <p>
          <Link to={SIGN_IN_PATH}>Back to sign in</Link>
        </p>
      </div>
    </SignedOutPage>
  );
}

/** Props for {@link ForgotPasswordForm}. */
interface ForgotPasswordFormProps {
  /** Called once the API accepts a request. */
  readonly onRequested: () => void;
}

/**
 * The form asking which address to send the link to.
 *
 * @param props - What to do once a request is accepted.
 * @returns The form.
 */
function ForgotPasswordForm({ onRequested }: ForgotPasswordFormProps) {
  const client = useAuthClient();
  const [email, setEmail] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  /**
   * Requests the link.
   *
   * @param event - The form submission.
   */
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    setIsBusy(true);
    client.requestPasswordReset({ email: email.trim() }).then(
      (outcome) => {
        setIsBusy(false);
        if (outcome.ok) {
          onRequested();
        } else {
          setProblem(describeEmailRefusal(outcome));
        }
      },
      (error: unknown) => {
        setIsBusy(false);
        setProblem(describeAccountError(error));
      }
    );
  };

  return (
    <form className="wl-sign-in-form" onSubmit={submit}>
      {problem === null ? null : (
        <p className="wl-sign-in-problem" role="alert">
          {problem}
        </p>
      )}
      <Field label="Email" hint="We will send a link to set a new password.">
        {(control) => (
          <Input
            {...control}
            name="email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit" loading={isBusy}>
        Send the link
      </Button>
    </form>
  );
}
