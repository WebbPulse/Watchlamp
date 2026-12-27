/**
 * React context carrying the Watchlamp client to the dashboard's pages.
 */

import { createContext, useContext } from 'react';

import type { WatchlampApi } from './client';

/** The client the dashboard's pages read through. */
export const WatchlampApiContext = createContext<WatchlampApi | null>(null);

/**
 * Returns the Watchlamp client provided above the caller.
 *
 * @returns The client.
 * @throws Error When no client is provided.
 */
export function useWatchlampApi(): WatchlampApi {
  const api = useContext(WatchlampApiContext);
  if (api === null) {
    throw new Error(
      'useWatchlampApi needs a WatchlampApiContext provider above it.'
    );
  }
  return api;
}
