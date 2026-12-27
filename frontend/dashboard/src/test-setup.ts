import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { cleanup, configure } from '@testing-library/react';
import { afterEach } from 'vitest';

configure({ asyncUtilTimeout: 5_000 });

/**
 * Unmounts what a test rendered, then empties the shared query cache.
 * Unmounting flushes pending effects that write to the cache, so clearing
 * first would let one test's rows reach the next.
 */
function resetBetweenTests(): void {
  cleanup();
  clearPolledQueryCache();
}

afterEach(resetBetweenTests);
