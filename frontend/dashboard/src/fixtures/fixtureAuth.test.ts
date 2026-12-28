import { describe, expect, it } from 'vitest';

import {
  createFixtureAuth,
  FIXTURE_CLOSED_EMAIL,
  FIXTURE_LINK_TOKEN,
  FIXTURE_REFUSALS,
  fixtureSignedInFrom,
} from './fixtureAuth';

describe('createFixtureAuth', () => {
  it('holds a session at load unless told otherwise', async () => {
    const signedIn = createFixtureAuth();
    const signedOut = createFixtureAuth({ signedIn: false });
    await Promise.all([signedIn.initialize(), signedOut.initialize()]);

    expect(signedIn.getAccessToken()).not.toBeNull();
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

  it.each([
    ['ada@example.com', 'EMAIL_VERIFICATION_REQUIRED'],
    [FIXTURE_CLOSED_EMAIL, 'REGISTRATION_DISABLED'],
  ])('answers a sign-up by %s with %s', async (email, code) => {
    const auth = createFixtureAuth({ signedIn: false });

    await expect(auth.register({ email, password: 'x' })).rejects.toMatchObject(
      { status: 403, body: { error_code: code } }
    );
  });

  it('accepts only its own verification token', async () => {
    const auth = createFixtureAuth({ signedIn: false });

    expect(
      await auth.confirmEmailVerification({ token: FIXTURE_LINK_TOKEN })
    ).toMatchObject({ ok: true });
    expect(
      await auth.confirmEmailVerification({ token: 'other' })
    ).toMatchObject({ ok: false, reason: 'invalid-link' });
  });

  it('accepts only its own reset token', async () => {
    const auth = createFixtureAuth({ signedIn: false });
    const newPassword = 'fixture password';

    expect(
      await auth.confirmPasswordReset({
        token: FIXTURE_LINK_TOKEN,
        newPassword,
      })
    ).toMatchObject({ ok: true });
    expect(
      await auth.confirmPasswordReset({ token: 'other', newPassword })
    ).toMatchObject({ ok: false, reason: 'invalid-link' });
  });
});

describe('fixtureSignedInFrom', () => {
  it('is signed out only when the URL says so', () => {
    expect(fixtureSignedInFrom('')).toBe(true);
    expect(fixtureSignedInFrom('?auth=signed-out')).toBe(false);
  });
});
