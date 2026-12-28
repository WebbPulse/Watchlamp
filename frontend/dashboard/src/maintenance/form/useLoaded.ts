import { useCallback, useEffect, useState } from 'react';

/** The state of a read that runs once. */
export interface Loaded<T> {
  /** What was read, or null until it is. */
  readonly data: T | null;
  /** Why the read failed, or null. */
  readonly error: unknown;
  /** Runs the read again after a failure. */
  readonly retry: () => void;
}

/**
 * Reads something once, never from a cache and never again by itself, so a
 * form filled from it is not changed under its user.
 *
 * @param load - The read. It runs again when this function changes identity.
 * @returns The read's state.
 */
export function useLoaded<T>(
  load: (signal: AbortSignal) => Promise<T>
): Loaded<T> {
  const [attempt, setAttempt] = useState(0);
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load(signal).then(
      (value) => {
        if (!signal.aborted) {
          setData(value);
          setError(null);
        }
      },
      (reason: unknown) => {
        if (!signal.aborted) {
          setError(reason);
        }
      }
    );
    return () => {
      controller.abort();
    };
  }, [load, attempt]);

  const retry = useCallback(() => {
    setError(null);
    setAttempt((count) => count + 1);
  }, []);
  return { data, error, retry };
}
