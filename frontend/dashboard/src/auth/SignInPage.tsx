import { useAuth } from '@webbpulse/auth/react';
import { Button, Field, Input } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';

import type { DataSource } from '../config';
import {
  describeSessionEnding,
  describeSignInError,
  SIGN_IN_MESSAGES,
} from './messages';
import { FORGOT_PASSWORD_PATH } from './paths';
import { SignedOutPage } from './SignedOutPage';

/** Props for {@link SignInPage}. */
export interface SignInPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The sign-in page: an email and password form beside the night street. The guest guard around it
 * leaves the page once a session exists. Accounts are not opened here, so it
 * offers no sign-up.
 *
 * @param props - The data source and the API origin.
 * @returns The page.
 */
export function SignInPage({ source, apiBaseUrl }: SignInPageProps) {
  return (
    <SignedOutPage
      source={source}
      apiBaseUrl={apiBaseUrl}
      testId="page-sign-in"
      title="Sign in"
    >
      <SignInForm />
      <div className="wl-account">
        <p>
          <Link to={FORGOT_PASSWORD_PATH}>Forgot your password?</Link>
        </p>
      </div>
    </SignedOutPage>
  );
}

/**
 * The credentials form, with why the last session ended or the last attempt
 * failed above it.
 *
 * @returns The form.
 */
function SignInForm() {
  const { login, isBusy, error, pendingMfa, sessionEnded } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  const problem =
    pendingMfa === null
      ? error && describeSignInError(error)
      : SIGN_IN_MESSAGES.secondFactor;
  const notice = describeSessionEnding(sessionEnded);

  /**
   * Signs in with the entered credentials. A refusal is not handled here: the
   * auth client records it, and the form renders it from there.
   *
   * @param event - The form submission.
   */
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy) {
      return;
    }
    login({ email: email.trim(), password }).catch(() => undefined);
  };

  return (
    <form className="wl-sign-in-form" onSubmit={submit}>
      {problem === null && notice !== null ? (
        <p className="wl-sign-in-notice" role="status">
          {notice}
        </p>
      ) : null}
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
      <Field label="Password">
        {(control) => (
          <Input
            {...control}
            name="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit" loading={isBusy}>
        Sign in
      </Button>
    </form>
  );
}
