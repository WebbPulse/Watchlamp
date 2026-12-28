import { describe, expect, it } from 'vitest';

import { checkIntegrationKey } from './rules';

describe('checkIntegrationKey', () => {
  it.each(['k'.repeat(16), 'k'.repeat(512), ` ${'k'.repeat(16)}\n`])(
    'accepts %j',
    (typed) => {
      expect(checkIntegrationKey(typed)).toBeNull();
    }
  );

  it.each([
    ['  ', /Enter the integration key/],
    [`${'k'.repeat(16)} ${'k'.repeat(16)}`, /spaces inside/],
    ['k'.repeat(15), /16 to 512/],
    ['k'.repeat(513), /16 to 512/],
  ])('refuses %j', (typed, problem) => {
    expect(checkIntegrationKey(typed)).toMatch(problem);
  });
});
