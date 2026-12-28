import { useAuthClient } from '@webbpulse/auth/react';
import { ApiError } from '@webbpulse/api-client';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';

import type { DataSource } from '../config';
import { ACCOUNT_MESSAGES, describeAccountError } from './accountMessages';
import { errorCodeOf } from './messages';
import { describePasswordProblem, PASSWORD_HINT } from './passwordRules';
import { SIGN_IN_PATH } from './paths';
import { ResendVerification } from './ResendVerification';
import { SignedOutPage } from './SignedOutPage';

/** Props for {@link SignUpPage}. */
export interface SignUpPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/** Which step of signing up the page shows. */
type SignUpStep =
  | { readonly kind: 'form'; readonly problem: string | null }
  | { readonly kind: 'closed' }
  | {
      readonly kind: 'check-email';
      readonly email: string;
      readonly sent: boolean;
    };

/** The page heading of each step. */
const TITLES: Readonly<Record<SignUpStep['kind'], string>> = {
  form: 'Sign up',
  closed: 'Sign-up is not open yet',
  'check-email': 'Check your email',
};

/**
 * The sign-up page. The API decides whether registration is open: while it is
 * closed the page says so, and nothing in the dashboard links here. A new
 * account gets no session until its address is confirmed, and an address that
 * already has one is answered the same way.
 *
 * @param props - The data source and the API origin.
 * @returns The page.
 */
export function SignUpPage({ source, apiBaseUrl }: SignUpPageProps) {
  const [step, setStep] = useState<SignUpStep>({ kind: 'form', problem: null });
  return (
    <SignedOutPage
      source={source}
      apiBaseUrl={apiBaseUrl}
      testId="page-sign-up"
      title={TITLES[step.kind]}
    >
      {step.kind === 'form' ? (
        <SignUpForm problem={step.problem} onStep={setStep} />
      ) : null}
      {step.kind === 'closed' ? (
        <div className="wl-account" role="status">
          <p>
            Watchlamp is not taking new accounts at the moment. No account was
            created.
          </p>
        </div>
      ) : null}
      {step.kind === 'check-email' ? (
        <div className="wl-account">
          {step.sent ? (
            <p role="status">
              We sent a message to <strong>{step.email}</strong>. Open the link
              in it to confirm your address, then sign in.
            </p>
          ) : (
            <p className="wl-sign-in-problem" role="alert">
              {ACCOUNT_MESSAGES.emailUnavailable}
            </p>
          )}
          <ResendVerification email={step.email} />
        </div>
      ) : null}
      <div className="wl-account">
        <p>
          Have an account? <Link to={SIGN_IN_PATH}>Sign in</Link>
        </p>
      </div>
    </SignedOutPage>
  );
}

/** Props for {@link SignUpForm}. */
interface SignUpFormProps {
  /** Why the last attempt failed, or null. */
  readonly problem: string | null;
  /** Receives the step the last attempt leads to. */
  readonly onStep: (step: SignUpStep) => void;
}

/**
 * The email and password form.
 *
 * @param props - The last problem and where outcomes go.
 * @returns The form.
 */
function SignUpForm({ problem, onStep }: SignUpFormProps) {
  const client = useAuthClient();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [passwordProblem, setPasswordProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  /**
   * Checks the password against the policy, then registers.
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
    const address = email.trim();
    setIsBusy(true);
    client
      .register({ email: address, password })
      .then(
        (): SignUpStep => ({ kind: 'check-email', email: address, sent: true }),
        (error: unknown) => stepAfterRefusal(error, address)
      )
      .then((step) => {
        setIsBusy(false);
        onStep(step);
      })
      .catch(() => undefined);
  };

  return (
    <form className="wl-sign-in-form" onSubmit={submit}>
      {problem === null ? null : (
        <p className="wl-sign-in-problem" role="alert">
          {problem}
        </p>
      )}
      <Field label="Email">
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
      <Field label="Password" hint={PASSWORD_HINT} error={passwordProblem}>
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
        Sign up
      </Button>
    </form>
  );
}

/**
 * Reads where a refused registration leads. The API refuses a session to every
 * new account until its address is confirmed, so that refusal is the success
 * path, and a failed send leaves an account that only needs another link.
 *
 * @param error - What the auth client threw.
 * @param email - The address that was registered.
 * @returns The next step.
 */
function stepAfterRefusal(error: unknown, email: string): SignUpStep {
  if (error instanceof ApiError) {
    switch (errorCodeOf(error.body)) {
      case 'REGISTRATION_DISABLED':
        return { kind: 'closed' };
      case 'EMAIL_VERIFICATION_REQUIRED':
        return { kind: 'check-email', email, sent: true };
      case 'EMAIL_UNAVAILABLE':
        return { kind: 'check-email', email, sent: false };
    }
    if (error.status === 422) {
      return { kind: 'form', problem: ACCOUNT_MESSAGES.passwordRefused };
    }
  }
  return { kind: 'form', problem: describeAccountError(error) };
}
