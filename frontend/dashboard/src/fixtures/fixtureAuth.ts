/**
 * The fixture sign-in for local development and end to end tests: the real
 * auth client over a `fetch` that answers `/api/auth/*` in memory. Like the
 * fixture data it is loaded only when the build sets
 * `VITE_DATA_SOURCE=fixture`.
 */

import { createAuthClient, type AuthClient } from '@webbpulse/auth';

/** The query parameter that starts signed out, as in `/?auth=signed-out`. */
export const FIXTURE_AUTH_PARAM = 'auth';

/** The emails that make the fixture sign-in fail, and how each one fails. */
export const FIXTURE_REFUSALS: ReadonlyMap<
  string,
  { readonly status: number; readonly code: string }
> = new Map([
  ['wrong@example.com', { status: 401, code: 'INVALID_CREDENTIALS' }],
  ['locked@example.com', { status: 429, code: 'TOO_MANY_ATTEMPTS' }],
  ['broken@example.com', { status: 503, code: 'SERVICE_UNAVAILABLE' }],
]);

/** The email whose fixture sign-up finds registration closed. */
export const FIXTURE_CLOSED_EMAIL = 'closed@example.com';

/** The one link token the fixture accepts; every other one is dead. */
export const FIXTURE_LINK_TOKEN = 'fixture-link';

/** What {@link createFixtureAuth} plays. */
export interface FixtureAuthOptions {
  /** Whether a session exists at load. Defaults to true. */
  readonly signedIn?: boolean;
}

/**
 * Builds the fixture auth client. Any email signs in with any password, except
 * the {@link FIXTURE_REFUSALS}.
 *
 * @param options - Whether a session exists at load.
 * @returns The client.
 */
export function createFixtureAuth(
  options: FixtureAuthOptions = {}
): AuthClient<unknown> {
  let signedIn = options.signedIn ?? true;

  /**
   * Answers one identity request from memory.
   *
   * @param input - The URL.
   * @param init - The request.
   * @returns The response.
   */
  const fixtureFetch: typeof fetch = (input, init) => {
    const url = input instanceof Request ? input.url : String(input);
    const path = new URL(url, window.location.origin).pathname;
    if (path.endsWith('/logout')) {
      signedIn = false;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const accountAnswer = answerAccountRequest(path, init?.body);
    if (accountAnswer !== null) {
      return Promise.resolve(accountAnswer);
    }
    if (path.endsWith('/login')) {
      const refusal = FIXTURE_REFUSALS.get(fieldOf(init?.body, 'email'));
      if (refusal !== undefined) {
        return Promise.resolve(refuse(refusal.status, refusal.code));
      }
      signedIn = true;
    }
    return Promise.resolve(
      signedIn
        ? Response.json({
            access_token: 'fixture',
            token_type: 'bearer',
            expires_in: 900,
          })
        : refuse(401, 'NOT_AUTHENTICATED')
    );
  };

  return createAuthClient({
    baseUrl: window.location.origin,
    clientOptions: { fetch: fixtureFetch, retries: 0 },
  });
}

/**
 * Reads whether a URL asks for a session at load.
 *
 * @param search - The URL's query string, such as `?auth=signed-out`.
 * @returns False only for `signed-out`.
 */
export function fixtureSignedInFrom(search: string): boolean {
  return new URLSearchParams(search).get(FIXTURE_AUTH_PARAM) !== 'signed-out';
}

/**
 * Answers the sign-up, email link and password reset requests, which hold no session. A
 * sign-up is answered as the API answers it while registration is open, except
 * for {@link FIXTURE_CLOSED_EMAIL}.
 *
 * @param path - The request's path.
 * @param body - The request body.
 * @returns The response, or null when the request is not one of these.
 */
function answerAccountRequest(path: string, body: unknown): Response | null {
  if (path.endsWith('/register')) {
    return fieldOf(body, 'email') === FIXTURE_CLOSED_EMAIL
      ? refuse(403, 'REGISTRATION_DISABLED')
      : refuse(403, 'EMAIL_VERIFICATION_REQUIRED');
  }
  if (path.endsWith('/verify-email') || path.endsWith('/reset')) {
    return Response.json({ sent: true });
  }
  if (path.endsWith('/verify-email/confirm')) {
    return fieldOf(body, 'token') === FIXTURE_LINK_TOKEN
      ? Response.json({ verified: true, user_id: 'fixture' })
      : refuse(400, 'INVALID_LINK');
  }
  if (path.endsWith('/reset/confirm')) {
    return fieldOf(body, 'token') === FIXTURE_LINK_TOKEN
      ? Response.json({ reset: true })
      : refuse(400, 'INVALID_LINK');
  }
  return null;
}

/**
 * Reads one text field out of a request body.
 *
 * @param body - The request body.
 * @param field - The field's name.
 * @returns The field, or an empty string.
 */
function fieldOf(body: unknown, field: string): string {
  const parsed: unknown = typeof body === 'string' ? JSON.parse(body) : null;
  if (typeof parsed !== 'object' || parsed === null) {
    return '';
  }
  const value: unknown = Object.entries(parsed).find(
    ([name]) => name === field
  )?.[1];
  return typeof value === 'string' ? value : '';
}

/**
 * Builds the API's error envelope.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns The response.
 */
function refuse(status: number, code: string): Response {
  return Response.json(
    {
      success: false,
      status,
      error_code: code,
      message: 'Refused by the fixture sign-in.',
      request_id: 'fixture',
    },
    { status }
  );
}
