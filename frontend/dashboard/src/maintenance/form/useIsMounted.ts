import { useCallback, useEffect, useRef } from 'react';

/**
 * Tells a finished request whether its page is still open, so it does not
 * navigate someone who has already gone elsewhere.
 *
 * @returns A function answering whether the component is mounted.
 */
export function useIsMounted(): () => boolean {
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return useCallback(() => mounted.current, []);
}
