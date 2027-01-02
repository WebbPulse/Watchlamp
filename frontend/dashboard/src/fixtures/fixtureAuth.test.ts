import { describe, expect, it } from 'vitest';

import {
  createFixtureAuth,
  FIXTURE_REFUSALS,
  fixtureSignedInFrom,
} from './fixtureAuth';

describe('createFixtureAuth', () => {
  it('holds a session at load unless told otherwise', async () => {
    const signedIn = createFixtureAuth();
    const signedOut = createFixtureAuth({ signedIn: false });
    await Promise.all([signedIn.initialize(), signedOut.initialize()]);

    expect(signedIn.getAccessToken()).not.toBeNull();
    expect(signedIn.getAccountId()).toBe('fixture-user');
    expect(signedOut.getAccessToken()).toBeNull();
  });

  it('signs in and out', async () => {
    const auth = createFixtureAuth({ signedIn: false });
    await auth.login({ email: 'ada@example.com', password: 'x' });
    expect(auth.getAccessToken()).not.toBeNull();

    await auth.logout();
    expect(auth.getAccessToken()).toBeNull();
    expect(await auth.refresh()).toBeNull();
  });

  it.each([...FIXTURE_REFUSALS])('refuses %s', async (email, { status }) => {
    const auth = createFixtureAuth({ signedIn: false });

    await expect(auth.login({ email, password: 'x' })).rejects.toMatchObject({
      status,
    });
  });
});

describe('fixtureSignedInFrom', () => {
  it('is signed out only when the URL says so', () => {
    expect(fixtureSignedInFrom('')).toBe(true);
    expect(fixtureSignedInFrom('?auth=signed-out')).toBe(false);
  });
});
