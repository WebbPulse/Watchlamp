import { describe, expect, it } from 'vitest';

import {
  bodyFrom,
  EMPTY_DRAFT,
  errorsIn,
  MAX_COMPONENTS,
} from './declareDraft';

const DRAFT = { ...EMPTY_DRAFT, title: ' Sign-in fails ', body: ' Looking. ' };

describe('errorsIn', () => {
  it('requires a title and a first update, and nothing else', () => {
    expect(Object.keys(errorsIn(EMPTY_DRAFT))).toEqual(['title', 'body']);
    expect(Object.keys(errorsIn({ ...DRAFT, title: '  ' }))).toEqual(['title']);
    expect(errorsIn(DRAFT)).toEqual({});
  });

  it('limits how many components are chosen', () => {
    const components = Array.from({ length: MAX_COMPONENTS + 1 }, (_, index) =>
      String(index)
    );

    expect(errorsIn({ ...DRAFT, components }).components).toMatch(/at most/);
    expect(errorsIn({ ...DRAFT, components: components.slice(1) })).toEqual({});
  });
});

describe('bodyFrom', () => {
  it('trims the text and keeps the choices', () => {
    expect(bodyFrom({ ...DRAFT, components: ['mon_auth'] })).toEqual({
      title: 'Sign-in fails',
      severity: 'error',
      status: 'investigating',
      body: 'Looking.',
      components: ['mon_auth'],
    });
  });
});
