import {
  readLinkToken,
  RESET_PASSWORD_PATH,
  type PasswordResetOutcome,
} from '@webbpulse/auth';
import { useAuthClient } from '@webbpulse/auth/react';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';
import { Link, useLocation } from 'react-router-dom';

import type { DataSource } from '../config';
import {
  ACCOUNT_MESSAGES,
  describeAccountError,
  describeEmailRefusal,
} from './accountMessages';
import { describePasswordProblem, PASSWORD_HINT } from './passwordRules';
import { FORGOT_PASSWORD_PATH, SIGN_IN_PATH } from './paths';
import { SignedOutPage } from './SignedOutPage';

/** Props for {@link ResetPasswordPage}. */
export interface ResetPasswordPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/** Which step of the reset the page shows. */
type ResetStep = 'form' | 'done' | 'dead-link' | 'password-refused';

/** The page heading of each step. */
const TITLES: Readonly<Record<ResetStep, string>> = {
  form: 'Set a new password',
  done: 'Password changed',
  'dead-link': 'This link no longer works',
  'password-refused': 'Ask for a new link',
};

/**
 * Where a mailed reset link lands. The API spends the link before it reads the
 * password, so a password it refuses costs the visitor the link and the page
 * asks for a new one.
 *
 * @param props - The data source and the API origin.
 * @returns The page.
 */
export function ResetPasswordPage({
  source,
  apiBaseUrl,
}: ResetPasswordPageProps) {
  const { pathname, search } = useLocation();
  const token = readLinkToken({
    url: `${pathname}${search}`,
    expectedPath: RESET_PASSWORD_PATH,
  });
  const [step, setStep] = useState<ResetStep>(
    token === null ? 'dead-link' : 'form'
  );
  return (
    <SignedOutPage
      source={source}
      apiBaseUrl={apiBaseUrl}
      testId="page-reset-password"
      title={TITLES[step]}
    >
      {step === 'form' && token !== null ? (
        <ResetPasswordForm token={token} onStep={setStep} />
      ) : null}
      {step === 'done' ? (
        <div className="wl-account">
          <p role="status">
            Your new password is set, and every session on your account has
            ended.
          </p>
          <p>
            <Link to={SIGN_IN_PATH}>Sign in</Link>
          </p>
        </div>
      ) : null}
      {step === 'dead-link' || step === 'password-refused' ? (
        <div className="wl-account">
          <p role="alert">
            {step === 'dead-link'
              ? 'The link may have expired or been used already.'
              : `${ACCOUNT_MESSAGES.passwordRefused} The link you used is spent, so you need another.`}
          </p>
          <p>
            <Link to={FORGOT_PASSWORD_PATH}>Get a new link</Link>
          </p>
        </div>
      ) : null}
    </SignedOutPage>
  );
}

/** Props for {@link ResetPasswordForm}. */
interface ResetPasswordFormProps {
  /** The link's token. */
  readonly token: string;
  /** Receives the step an attempt leads to. */
  readonly onStep: (step: ResetStep) => void;
}

/**
 * The new password form.
 *
 * @param props - The token and where outcomes go.
 * @returns The form.
 */
function ResetPasswordForm({ token, onStep }: ResetPasswordFormProps) {
  const client = useAuthClient();
  const [password, setPassword] = useState('');
  const [passwordProblem, setPasswordProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  /**
   * Moves the page on, or explains a refusal that leaves the link usable.
   *
   * @param outcome - What the API answered.
   */
  const settle = (outcome: PasswordResetOutcome) => {
    if (outcome.ok) {
      onStep('done');
    } else if (outcome.reason === 'invalid-link') {
      onStep('dead-link');
    } else if (outcome.reason === 'password-rejected') {
      onStep('password-refused');
    } else {
      setProblem(describeEmailRefusal(outcome));
    }
  };

  /**
   * Checks the password against the policy, then spends the link.
   *
   * @param event - The form submission.
   */
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    const refused = describePasswordProblem(password);
    setPasswordProblem(refused);
    if (refused !== null) {
      return;
    }
    setIsBusy(true);
    client.confirmPasswordReset({ token, newPassword: password }).then(
      (outcome) => {
        setIsBusy(false);
        settle(outcome);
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
      <Field label="New password" hint={PASSWORD_HINT} error={passwordProblem}>
        {(control) => (
          <Input
            {...control}
            name="password"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit" loading={isBusy}>
        Set password
      </Button>
    </form>
  );
}
