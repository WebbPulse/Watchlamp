import { createApiClient } from '@webbpulse/api-client';
import {
  clearPolledQueryCache,
  getPolledQueryData,
} from '@webbpulse/api-client/react';
import {
  createStubAuthClient,
  jsonResponse,
  mockFetch,
  stubAccessToken,
  stubAuthClient,
  tokenResponse,
  unauthorizedResponse,
  type RouteTable,
} from '@webbpulse/auth/testing';
import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createLiveApi } from '../api/client';
import { fixtureMonitors } from '../fixtures/fixtureApi';
import { CONTACT_EMAIL } from '../legal/facts';
import { renderDashboard, TEST_API_BASE_URL } from '../test-utils';
import { SIGN_IN_MESSAGES } from './messages';

afterEach(() => {
  clearPolledQueryCache();
});

const MONITORS = { items: fixtureMonitors().slice(0, 1), next_cursor: null };
const MONITOR_NAME = MONITORS.items[0]!.name;

const ADA_TOKEN = stubAccessToken('ada', 'a1');
const ADA_RENEWED_TOKEN = stubAccessToken('ada', 'a2');
const GRACE_TOKEN = stubAccessToken('grace', 'g1');
const UNREADABLE_TOKEN = 'names-no-account';

/**
 * Opens the whole dashboard over a stubbed network, wired as the entry point
 * wires it: the reads share the auth client's session.
 *
 * @param routes - What each route answers.
 * @param path - The path to open.
 * @returns The network double, the auth client and the page reload spy.
 */
function openDashboard(routes: RouteTable, path = '/') {
  const network = mockFetch(routes, { baseUrl: TEST_API_BASE_URL });
  const auth = stubAuthClient({
    baseUrl: TEST_API_BASE_URL,
    fetch: network.fetch,
  });
  const http = createApiClient({
    baseUrl: TEST_API_BASE_URL,
    auth,
    fetch: network.fetch,
    retries: 0,
    probePath: null,
    shareReads: false,
  });
  const reloadPage = vi.fn<() => void>();
  renderDashboard(createLiveApi({ http }), path, auth, reloadPage);
  return { network, auth, reloadPage };
}

/**
 * Fills the form in and submits it.
 *
 * @param email - The email to type.
 */
async function submitCredentials(email = 'ada@example.com'): Promise<void> {
  fireEvent.change(await screen.findByLabelText('Email'), {
    target: { value: email },
  });
  fireEvent.change(screen.getByLabelText('Password'), {
    target: { value: 'correct horse' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

/**
 * An answer in the API's error envelope.
 *
 * @param status - The HTTP status.
 * @param code - The error code.
 * @returns A route handler giving that answer.
 */
function refusal(status: number, code: string) {
  return () =>
    jsonResponse(
      { success: false, status, error_code: code, message: 'x' },
      status
    );
}

describe('the route guard', () => {
  it('sends a visitor with no session to sign in, reading nothing', async () => {
    const { network } = openDashboard({
      'POST /api/auth/refresh': () => unauthorizedResponse(),
    });

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Sign in' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('navigation', { name: 'Primary' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(network.requests.map((request) => request.path)).toEqual([
      '/api/auth/refresh',
    ]);
  });

  it('restores a session from the refresh cookie and reads with its token', async () => {
    const { network } = openDashboard({
      'POST /api/auth/refresh': () => tokenResponse(ADA_TOKEN),
      'GET /v1/monitors': { body: MONITORS },
    });

    expect(await screen.findByText(MONITOR_NAME)).toBeInTheDocument();
    const read = network.requests.find((r) => r.path === '/v1/monitors');
    expect(read?.headers.get('authorization')).toBe(`Bearer ${ADA_TOKEN}`);
  });

  it('shows neither the form nor the dashboard while the session is unknown', () => {
    renderDashboard(
      createLiveApi({
        http: createApiClient({ baseUrl: TEST_API_BASE_URL }),
      }),
      '/',
      createStubAuthClient<unknown>('loading')
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      'Checking your session'
    );
    expect(screen.queryByTestId('page-dashboard')).not.toBeInTheDocument();
  });

  it('keeps the marker the deployed journey checks on the sign-in page', async () => {
    openDashboard({ 'POST /api/auth/refresh': () => unauthorizedResponse() });

    expect(await screen.findByTestId('page-dashboard')).toHaveAttribute(
      'data-api-base-url',
      TEST_API_BASE_URL
    );
  });

  it('offers no way to open an account', async () => {
    openDashboard({ 'POST /api/auth/refresh': () => unauthorizedResponse() });

    await screen.findByLabelText('Email');
    expect(
      screen.getAllByRole('link').map((link) => link.getAttribute('href'))
    ).toEqual([`mailto:${CONTACT_EMAIL}`, '/privacy', '/terms', '/contact']);
    expect(screen.queryByText(/sign up|create|register/i)).toBeNull();
  });
});

describe('signing in', () => {
  it('sends the credentials and returns to the page first asked for', async () => {
    const { network } = openDashboard(
      {
        'POST /api/auth/refresh': () => unauthorizedResponse(),
        'POST /api/auth/login': () => tokenResponse(),
      },
      '/incidents'
    );
    await submitCredentials(' ada@example.com ');

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Incidents' })
    ).toBeInTheDocument();
    expect(
      network.requests.find((r) => r.path === '/api/auth/login')?.body
    ).toEqual({ email: 'ada@example.com', password: 'correct horse' });
  });

  it('refuses to return to another site', async () => {
    openDashboard(
      {
        'POST /api/auth/refresh': () => tokenResponse(),
        'GET /v1/monitors': { body: MONITORS },
      },
      '/sign-in?returnTo=https%3A%2F%2Fevil.example%2F'
    );

    expect(await screen.findByText(MONITOR_NAME)).toBeInTheDocument();
  });

  it.each([
    [
      'a wrong password',
      refusal(401, 'INVALID_CREDENTIALS'),
      SIGN_IN_MESSAGES.wrongCredentials,
    ],
    [
      'a locked account',
      refusal(429, 'TOO_MANY_ATTEMPTS'),
      SIGN_IN_MESSAGES.tooManyAttempts,
    ],
    [
      'the rate limit',
      refusal(429, 'RATE_LIMITED'),
      SIGN_IN_MESSAGES.tooManyAttempts,
    ],
    [
      'password sign-in turned off',
      refusal(403, 'PASSWORDS_DISABLED'),
      SIGN_IN_MESSAGES.passwordsDisabled,
    ],
    [
      'a server error',
      refusal(503, 'SERVICE_UNAVAILABLE'),
      SIGN_IN_MESSAGES.serverError,
    ],
    [
      'an unexpected refusal',
      refusal(422, 'VALIDATION_ERROR'),
      SIGN_IN_MESSAGES.unknown,
    ],
    [
      'a second factor',
      () => jsonResponse({ mfa_required: true, mfa_ticket: 'x', factors: [] }),
      SIGN_IN_MESSAGES.secondFactor,
    ],
  ])('says what went wrong for %s', async (_case, answer, message) => {
    openDashboard({
      'POST /api/auth/refresh': () => unauthorizedResponse(),
      'POST /api/auth/login': answer,
    });
    await submitCredentials();

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com');
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled();
  });

  it.each([
    ['TOO_MANY_ATTEMPTS', '900', 'Try again in 15 minutes.'],
    ['TOO_MANY_ATTEMPTS', '61', 'Try again in 2 minutes.'],
    ['RATE_LIMITED', '60', 'Try again in 1 minute.'],
    ['RATE_LIMITED', '30', 'Try again in 30 seconds.'],
    ['RATE_LIMITED', '1', 'Try again in 1 second.'],
    ['RATE_LIMITED', '0', 'Wait a while, then try again.'],
    ['RATE_LIMITED', 'soon', 'Wait a while, then try again.'],
  ])(
    'says how long to wait on %s with Retry-After %s',
    async (code, retryAfter, sentence) => {
      openDashboard({
        'POST /api/auth/refresh': () => unauthorizedResponse(),
        'POST /api/auth/login': () => {
          const response = refusal(429, code)();
          response.headers.set('Retry-After', retryAfter);
          return response;
        },
      });
      await submitCredentials();

      expect(await screen.findByRole('alert')).toHaveTextContent(
        `Too many attempts. ${sentence}`
      );
    }
  );

  it('says so when the API cannot be reached', async () => {
    openDashboard({
      'POST /api/auth/refresh': () => unauthorizedResponse(),
      'POST /api/auth/login': () => {
        throw new TypeError('Failed to fetch');
      },
    });
    await submitCredentials();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      SIGN_IN_MESSAGES.unreachable
    );
  });

  it('says so when the session check itself failed', async () => {
    openDashboard({
      'POST /api/auth/refresh': refusal(500, 'INTERNAL_ERROR'),
    });

    expect(await screen.findByRole('alert')).toHaveTextContent(
      SIGN_IN_MESSAGES.serverError
    );
  });
});

describe('a session in use', () => {
  it('refreshes once and replays a read the API refused', async () => {
    let refreshes = 0;
    const { network } = openDashboard({
      'POST /api/auth/refresh': () => {
        refreshes += 1;
        return tokenResponse(refreshes === 1 ? ADA_TOKEN : ADA_RENEWED_TOKEN);
      },
      'GET /v1/monitors': (request) =>
        request.headers.get('authorization') === `Bearer ${ADA_RENEWED_TOKEN}`
          ? jsonResponse(MONITORS)
          : unauthorizedResponse(),
    });

    expect(await screen.findByText(MONITOR_NAME)).toBeInTheDocument();
    expect(network.requests.map((request) => request.path)).toEqual([
      '/api/auth/refresh',
      '/v1/monitors',
      '/api/auth/refresh',
      '/v1/monitors',
    ]);
  });

  it('goes to sign in, saying why, when the refresh is refused too', async () => {
    let refreshes = 0;
    openDashboard({
      'POST /api/auth/refresh': () => {
        refreshes += 1;
        return refreshes === 1 ? tokenResponse() : unauthorizedResponse();
      },
      'GET /v1/monitors': () => unauthorizedResponse(),
    });

    expect(
      await screen.findByText(SIGN_IN_MESSAGES.sessionExpired)
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Email')).toBeInTheDocument();
  });

  it('signs out at the API and drops what the session had read', async () => {
    let reads = 0;
    const { network, auth } = openDashboard({
      'POST /api/auth/refresh': () => tokenResponse(),
      'POST /api/auth/logout': { status: 204 },
      'POST /api/auth/login': () => tokenResponse(GRACE_TOKEN),
      'GET /v1/monitors': () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(MONITORS)
          : jsonResponse({ items: [], next_cursor: null });
      },
    });
    await screen.findByText(MONITOR_NAME);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    expect(
      await screen.findByText(SIGN_IN_MESSAGES.signedOut)
    ).toBeInTheDocument();
    expect(auth.getAccessToken()).toBeNull();
    expect(
      network.requests.some((request) => request.path === '/api/auth/logout')
    ).toBe(true);

    await submitCredentials('grace@example.com');
    expect(await screen.findByTestId('state-empty')).toBeInTheDocument();
    expect(screen.queryByText(MONITOR_NAME)).not.toBeInTheDocument();
  });

  it('leaves the dashboard when the session ends elsewhere', async () => {
    const auth = createStubAuthClient<unknown>({ user: null });
    renderDashboard(
      createLiveApi({
        http: createApiClient({
          baseUrl: TEST_API_BASE_URL,
          fetch: mockFetch({ 'GET /v1/monitors': { body: MONITORS } }).fetch,
        }),
      }),
      '/incidents',
      auth
    );
    expect(screen.getByRole('navigation')).toBeInTheDocument();

    act(() => {
      auth.moveTo('signed-out');
    });
    expect(await screen.findByLabelText('Email')).toBeInTheDocument();
  });
});

describe('a session tied to one account', () => {
  it.each([
    ['another account', GRACE_TOKEN],
    ['no readable account', UNREADABLE_TOKEN],
  ])(
    'drops what it read and reloads once when a refresh names %s',
    async (_case, renewedToken) => {
      let refreshes = 0;
      const { network, auth, reloadPage } = openDashboard({
        'POST /api/auth/refresh': () => {
          refreshes += 1;
          return tokenResponse(refreshes === 1 ? ADA_TOKEN : renewedToken);
        },
        'GET /v1/monitors': { body: MONITORS },
      });
      await screen.findByText(MONITOR_NAME);
      expect(getPolledQueryData(['monitors', 'live'])).toBeDefined();

      await act(async () => {
        await auth.refresh();
      });

      expect(reloadPage).toHaveBeenCalledTimes(1);
      expect(screen.queryByText(MONITOR_NAME)).not.toBeInTheDocument();
      expect(getPolledQueryData(['monitors', 'live'])).toBeUndefined();
      expect(auth.getAccessToken()).toBeNull();
      expect(network.requests.map((request) => request.path)).toEqual([
        '/api/auth/refresh',
        '/v1/monitors',
        '/api/auth/refresh',
      ]);
    }
  );

  it('does not resend a refused read as another account', async () => {
    let refreshes = 0;
    const { network, reloadPage } = openDashboard({
      'POST /api/auth/refresh': () => {
        refreshes += 1;
        return tokenResponse(refreshes === 1 ? ADA_TOKEN : GRACE_TOKEN);
      },
      'GET /v1/monitors': () => unauthorizedResponse(),
    });

    await vi.waitFor(() => {
      expect(reloadPage).toHaveBeenCalledTimes(1);
    });
    expect(
      network.requests.map((request) => [
        request.path,
        request.headers.get('authorization'),
      ])
    ).toEqual([
      ['/api/auth/refresh', null],
      ['/v1/monitors', `Bearer ${ADA_TOKEN}`],
      ['/api/auth/refresh', `Bearer ${ADA_TOKEN}`],
    ]);
  });

  it('says why a sign-in that names no account was refused, and stays put', async () => {
    const { network, auth, reloadPage } = openDashboard({
      'POST /api/auth/refresh': () => unauthorizedResponse(),
      'POST /api/auth/login': () => tokenResponse(UNREADABLE_TOKEN),
    });
    await submitCredentials();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      SIGN_IN_MESSAGES.accountUnknown
    );
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled();
    expect(auth.getAccessToken()).toBeNull();
    expect(reloadPage).not.toHaveBeenCalled();
    expect(network.requests.map((request) => request.path)).toEqual([
      '/api/auth/refresh',
      '/api/auth/login',
    ]);
  });

  it('lands on sign in, saying why, when a page load names no account', async () => {
    const { network, reloadPage } = openDashboard({
      'POST /api/auth/refresh': () => tokenResponse(UNREADABLE_TOKEN),
    });

    expect(await screen.findByRole('alert')).toHaveTextContent(
      SIGN_IN_MESSAGES.accountUnknown
    );
    expect(screen.getByLabelText('Email')).toBeInTheDocument();
    expect(reloadPage).not.toHaveBeenCalled();
    expect(network.requests.map((request) => request.path)).toEqual([
      '/api/auth/refresh',
    ]);
  });
});
