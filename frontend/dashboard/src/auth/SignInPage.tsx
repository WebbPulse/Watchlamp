import { useAuth } from '@webbpulse/auth/react';
import { Button, Field, Input, ThemeToggle } from '@webbpulse/ui';
import { useState, type FormEvent } from 'react';

import { FixtureBanner } from '../components/FixtureBanner';
import { ProductMark } from '../components/ProductMark';
import { StreetScene } from '../components/StreetScene';
import type { DataSource } from '../config';
import { SiteFooter } from '../legal/SiteFooter';
import { themeStore } from '../theme';
import {
  describeSessionEnding,
  describeSignInError,
  SIGN_IN_MESSAGES,
} from './messages';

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
  const isFixture = source === 'fixture';
  return (
    <div
      className="wl-app"
      data-testid="page-dashboard"
      data-api-base-url={apiBaseUrl}
      data-source={source}
    >
      <header className="wl-header">
        <div className="wl-header-inner">
          <span className="wl-brand">
            <ProductMark />
            <span className="wl-wordmark">watchlamp</span>
          </span>
          <div className="wl-header-tools wl-header-tools-end">
            <ThemeToggle store={themeStore} className="wl-theme-toggle" />
          </div>
        </div>
      </header>
      {isFixture ? <FixtureBanner /> : null}
      <main className="wl-main wl-sign-in" data-testid="page-sign-in">
        <section className="wl-card wl-sign-in-card">
          <h1 className="wl-page-title">Sign in</h1>
          <SignInForm />
        </section>
        <div className="wl-night">
          <StreetScene />
          <p className="wl-night-line">The night shift for your endpoints.</p>
        </div>
      </main>
      <SiteFooter />
    </div>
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
