import type { ReactNode } from 'react';

import { useWatchlampApi } from '../api/context';
import { EmptyMessage } from './states';

/** Props for {@link RequireSession}. */
export interface RequireSessionProps {
  /** What the signed-out state calls the data, such as `monitors`. */
  readonly subject: string;
  /** The content that reads tenant data. */
  readonly children: ReactNode;
}

/**
 * Renders its children only when a tenant session exists. Without one it
 * says so instead, and sends no request the API would refuse.
 *
 * @param props - The subject and the content.
 * @returns The content, or the signed-out state.
 */
export function RequireSession({ subject, children }: RequireSessionProps) {
  const api = useWatchlampApi();
  if (!api.signedIn) {
    return (
      <EmptyMessage
        title={`Sign in to see your ${subject}`}
        message="Dashboard sign-in is not available yet, so no tenant data is loaded."
      />
    );
  }
  return children;
}
