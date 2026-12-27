/**
 * The loading, empty and error states every dashboard page shares, drawn
 * with the `@webbpulse/ui` primitives in Watchlamp's theme.
 */

import { errorMessage } from '@webbpulse/api-client';
import { EmptyState, LoadError, SkeletonRows } from '@webbpulse/ui';
import type { ReactNode } from 'react';

import { StreetScene } from './StreetScene';

/** Props for {@link LoadingState}. */
export interface LoadingStateProps {
  /** What a screen reader hears while the rows stand in, such as `Loading monitors`. */
  readonly label: string;
  /** How many placeholder rows to draw. Defaults to 6. */
  readonly rows?: number;
}

/**
 * Placeholder rows shown while a read is in flight. They hold no text, so
 * nothing on screen can be mistaken for data.
 *
 * @param props - The spoken label and the row count.
 * @returns The busy placeholder.
 */
export function LoadingState({ label, rows = 6 }: LoadingStateProps) {
  return (
    <SkeletonRows
      className="wl-loading"
      count={rows}
      label={label}
      data-testid="state-loading"
    />
  );
}

/** Props for {@link EmptyMessage}. */
export interface EmptyMessageProps {
  /** A short heading. */
  readonly title: string;
  /** The sentence saying why there is nothing here. */
  readonly message: ReactNode;
  /** The control that fills the space, if there is one. */
  readonly action?: ReactNode;
}

/**
 * The quiet state a page or list shows when it has nothing in it, under the
 * night street with its one lit window.
 *
 * @param props - The title, message and optional action.
 * @returns The empty state.
 */
export function EmptyMessage({ title, message, action }: EmptyMessageProps) {
  return (
    <EmptyState
      className="wl-empty"
      icon={<StreetScene framing="wide" />}
      title={title}
      message={message}
      action={action}
      data-testid="state-empty"
    />
  );
}

/** Props for {@link ErrorState}. */
export interface ErrorStateProps {
  /** What failed: an `ApiError` or any thrown value. */
  readonly error: unknown;
  /** The sentence shown when the error carries no message of its own. */
  readonly fallback: string;
  /** Runs the failed read again. */
  readonly onRetry?: () => void;
}

/**
 * The alert a page shows when a read failed, with the API's own message when
 * it sent one and a retry that runs the same read again.
 *
 * @param props - The error, the fallback sentence and the retry.
 * @returns The error alert.
 */
export function ErrorState({ error, fallback, onRetry }: ErrorStateProps) {
  return (
    <LoadError
      className="wl-error"
      message={errorMessage(error, fallback)}
      data-testid="state-error"
      {...(onRetry === undefined ? {} : { onRetry })}
    />
  );
}
