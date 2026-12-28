import {
  useAuthClient,
  useEmailVerificationLink,
  type EmailVerificationLinkState,
} from '@webbpulse/auth/react';
import { Button, Spinner } from '@webbpulse/ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';

import type { DataSource } from '../config';
import { ACCOUNT_MESSAGES } from './accountMessages';
import { SIGN_IN_MESSAGES } from './messages';
import { SIGN_IN_PATH } from './paths';
import { ResendVerification } from './ResendVerification';
import { SignedOutPage } from './SignedOutPage';
import { useMailedLink } from './useMailedLink';

/** Props for {@link VerifyEmailPage}. */
export interface VerifyEmailPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * Where a mailed verification link lands. It spends the link's token once and
 * says how that went.
 *
 * @param props - The data source and the API origin.
 * @returns The page.
 */
export function VerifyEmailPage(props: VerifyEmailPageProps) {
  const url = useMailedLink();
  const [attempt, setAttempt] = useState(0);
  return (
    <VerifyEmailAttempt
      key={attempt}
      {...props}
      url={url}
      onRetry={() => {
        setAttempt((current) => current + 1);
      }}
    />
  );
}

/** Props for {@link VerifyEmailAttempt}. */
interface VerifyEmailAttemptProps extends VerifyEmailPageProps {
  /** The link as it was opened, token included. */
  readonly url: string;
  /** Starts over with the same link. */
  readonly onRetry: () => void;
}

/**
 * One attempt at spending the link.
 *
 * @param props - The page's props and how to start over.
 * @returns The page in the attempt's state.
 */
function VerifyEmailAttempt({
  source,
  apiBaseUrl,
  url,
  onRetry,
}: VerifyEmailAttemptProps) {
  const client = useAuthClient();
  const state = useEmailVerificationLink({ client, url });
  return (
    <SignedOutPage
      source={source}
      apiBaseUrl={apiBaseUrl}
      testId="page-verify-email"
      title={titleOf(state)}
    >
      <VerifyEmailOutcome state={state} onRetry={onRetry} />
    </SignedOutPage>
  );
}

/** Props for {@link VerifyEmailOutcome}. */
interface VerifyEmailOutcomeProps {
  /** How far the attempt got. */
  readonly state: EmailVerificationLinkState;
  /** Starts over with the same link. */
  readonly onRetry: () => void;
}

/**
 * What the card says for each outcome. The API does not say whether a dead
 * link expired, was used or never existed, so they share one answer.
 *
 * @param props - The outcome and how to start over.
 * @returns The card's content.
 */
function VerifyEmailOutcome({ state, onRetry }: VerifyEmailOutcomeProps) {
  if (state.kind === 'confirming') {
    return <Spinner label="Confirming your email" />;
  }
  if (state.kind === 'confirmed') {
    return (
      <div className="wl-account">
        <p role="status">Your address is confirmed. You can sign in now.</p>
        <p>
          <Link to={SIGN_IN_PATH}>Sign in</Link>
        </p>
      </div>
    );
  }
  if (isDeadLink(state)) {
    return (
      <div className="wl-account">
        <p role="alert">
          The link may have expired or been used already. If you have confirmed
          this address before, <Link to={SIGN_IN_PATH}>sign in</Link>. Otherwise
          ask for a new link.
        </p>
        <ResendVerification />
      </div>
    );
  }
  return (
    <div className="wl-account">
      <p className="wl-sign-in-problem" role="alert">
        {describeRetryable(state)}
      </p>
      <Button onClick={onRetry}>Try again</Button>
    </div>
  );
}

/**
 * Whether an outcome means the link can never work.
 *
 * @param state - The outcome.
 * @returns True for a refused or missing token.
 */
function isDeadLink(state: EmailVerificationLinkState): boolean {
  return (
    state.kind === 'missing-token' ||
    (state.kind === 'refused' && state.reason === 'invalid-link')
  );
}

/**
 * Says why the link could not be checked, when it may still work.
 *
 * @param state - The outcome.
 * @returns The sentence to show.
 */
function describeRetryable(state: EmailVerificationLinkState): string {
  if (state.kind === 'refused') {
    return state.reason === 'rate-limited'
      ? SIGN_IN_MESSAGES.tooManyAttempts
      : ACCOUNT_MESSAGES.serverError;
  }
  return SIGN_IN_MESSAGES.unreachable;
}

/**
 * Names the page for an outcome.
 *
 * @param state - The outcome.
 * @returns The heading.
 */
function titleOf(state: EmailVerificationLinkState): string {
  if (state.kind === 'confirming') {
    return 'Confirming your email';
  }
  if (state.kind === 'confirmed') {
    return 'Email confirmed';
  }
  return isDeadLink(state)
    ? 'This link no longer works'
    : 'We could not check this link';
}
