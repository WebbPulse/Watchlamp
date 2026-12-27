import {
  getPolledQueryData,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { render } from '@testing-library/react';
import { useEffect } from 'react';
import { describe, expect, it } from 'vitest';

const LEAK_KEY = ['test-setup', 'leak'];

/**
 * Writes to the shared query cache as it unmounts, as a list does when its
 * pending snapshot is flushed by the unmount.
 *
 * @returns Nothing to draw.
 */
function WritesOnUnmount(): null {
  useEffect(
    () => () => {
      setPolledQueryData(LEAK_KEY, 'left behind');
    },
    []
  );
  return null;
}

describe('the shared test teardown', () => {
  it('lets a test end with a component that writes on unmount', () => {
    render(<WritesOnUnmount />);

    expect(getPolledQueryData(LEAK_KEY)).toBeUndefined();
  });

  it('starts the next test with an empty query cache', () => {
    expect(getPolledQueryData(LEAK_KEY)).toBeUndefined();
  });
});
