import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type { AuthClient } from '@webbpulse/auth';
import { AuthProvider } from '@webbpulse/auth/react';
import { RequireAuth, RequireGuest } from '@webbpulse/auth/react-router';
import { Navigate, Route, Routes } from 'react-router-dom';

import type { WatchlampApi } from './api/client';
import { WatchlampApiContext } from './api/context';
import { HOME_PATH, SIGN_IN_PATH } from './auth/paths';
import { SessionPending } from './auth/SessionPending';
import { SignInPage } from './auth/SignInPage';
import { AppFrame } from './components/AppFrame';
import { ContactPage } from './legal/ContactPage';
import { CONTACT_PATH, PRIVACY_PATH, TERMS_PATH } from './legal/facts';
import { PrivacyPage } from './legal/PrivacyPage';
import { TermsPage } from './legal/TermsPage';
import { MonitorDetailPage } from './monitors/MonitorDetailPage';
import { MonitorListPage } from './monitors/MonitorListPage';
import { NAV_ITEMS } from './navigation';
import { ComingSoonPage } from './pages/ComingSoonPage';
import { NotFoundPage } from './pages/NotFoundPage';

/** Props for {@link App}. */
export interface AppProps {
  /** The client every page reads through. */
  readonly api: WatchlampApi;
  /** The session every route but sign-in and the public pages requires. */
  readonly auth: AuthClient<unknown>;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The Watchlamp dashboard: the frame and its routes behind sign-in,
 * and the public privacy, terms and contact pages.
 * A router must be provided above it. What one session read is dropped from
 * the shared cache when it ends, so the next one never sees it.
 *
 * @param props - The clients and the API origin.
 * @returns The routed application.
 */
export function App({ api, auth, apiBaseUrl }: AppProps) {
  return (
    <AuthProvider client={auth} onSessionEnded={clearPolledQueryCache}>
      <WatchlampApiContext value={api}>
        <Routes>
          <Route path={PRIVACY_PATH} element={<PrivacyPage />} />
          <Route path={TERMS_PATH} element={<TermsPage />} />
          <Route path={CONTACT_PATH} element={<ContactPage />} />
          <Route
            element={
              <RequireGuest
                home={HOME_PATH}
                signInPath={SIGN_IN_PATH}
                identityOrigin={apiBaseUrl}
                fallback={<SessionPending />}
              />
            }
          >
            <Route
              path={SIGN_IN_PATH}
              element={
                <SignInPage source={api.source} apiBaseUrl={apiBaseUrl} />
              }
            />
          </Route>
          <Route
            element={
              <RequireAuth
                signInPath={SIGN_IN_PATH}
                fallback={<SessionPending />}
              />
            }
          >
            <Route
              element={<AppFrame source={api.source} apiBaseUrl={apiBaseUrl} />}
            >
              <Route index element={<Navigate to={HOME_PATH} replace />} />
              <Route path={HOME_PATH} element={<MonitorListPage />} />
              <Route
                path="/monitors/:monitorId"
                element={<MonitorDetailPage />}
              />
              {NAV_ITEMS.filter((item) => item.path !== HOME_PATH).map(
                (item) => (
                  <Route
                    key={item.path}
                    path={item.path}
                    element={<ComingSoonPage title={item.label} />}
                  />
                )
              )}
              <Route path="*" element={<NotFoundPage />} />
            </Route>
          </Route>
        </Routes>
      </WatchlampApiContext>
    </AuthProvider>
  );
}
