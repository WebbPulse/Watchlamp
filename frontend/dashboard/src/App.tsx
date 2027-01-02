import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import {
  RESET_PASSWORD_PATH,
  VERIFY_EMAIL_PATH,
  type AuthClient,
} from '@webbpulse/auth';
import { AuthProvider } from '@webbpulse/auth/react';
import { RequireAuth, RequireGuest } from '@webbpulse/auth/react-router';
import { Navigate, Route, Routes } from 'react-router-dom';

import { ChannelPage } from './alerts/channel/ChannelPage';
import { NewChannelPage } from './alerts/channel/NewChannelPage';
import { ALERTS_PATH } from './alerts/channels';
import { AlertChannelsPage } from './alerts/list/AlertChannelsPage';
import type { WatchlampApi } from './api/client';
import { WatchlampApiContext } from './api/context';
import { ForgotPasswordPage } from './auth/ForgotPasswordPage';
import {
  FORGOT_PASSWORD_PATH,
  HOME_PATH,
  SIGN_IN_PATH,
  SIGN_UP_PATH,
} from './auth/paths';
import { ResetPasswordPage } from './auth/ResetPasswordPage';
import { SessionPending } from './auth/SessionPending';
import { SignInPage } from './auth/SignInPage';
import { SignUpPage } from './auth/SignUpPage';
import { VerifyEmailPage } from './auth/VerifyEmailPage';
import { AppFrame } from './components/AppFrame';
import { ContactPage } from './legal/ContactPage';
import { CONTACT_PATH, PRIVACY_PATH, TERMS_PATH } from './legal/facts';
import { PrivacyPage } from './legal/PrivacyPage';
import { TermsPage } from './legal/TermsPage';
import { EditMaintenancePage } from './maintenance/form/EditMaintenancePage';
import { NewMaintenancePage } from './maintenance/form/NewMaintenancePage';
import { MaintenancePage } from './maintenance/MaintenancePage';
import {
  EDIT_MAINTENANCE_PATH,
  MAINTENANCE_PATH,
  NEW_MAINTENANCE_PATH,
} from './maintenance/paths';
import { EditMonitorPage } from './monitors/form/EditMonitorPage';
import { NewMonitorPage } from './monitors/form/NewMonitorPage';
import { CheckHistoryPage } from './monitors/history/CheckHistoryPage';
import { MonitorDetailPage } from './monitors/MonitorDetailPage';
import { MonitorListPage } from './monitors/MonitorListPage';
import {
  EDIT_MONITOR_PATH,
  MONITOR_CHECKS_PATH,
  NEW_MONITOR_PATH,
} from './monitors/paths';
import { NAV_ITEMS } from './navigation';
import { ComingSoonPage } from './pages/ComingSoonPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { STATUS_PAGES_PATH } from './statusPages/paths';
import { StatusPageDetailPage } from './statusPages/StatusPageDetailPage';
import { StatusPageListPage } from './statusPages/StatusPageListPage';

/** The sections with a page of their own; the rest say they are coming. */
const BUILT_PATHS: ReadonlySet<string> = new Set([
  HOME_PATH,
  ALERTS_PATH,
  STATUS_PAGES_PATH,
  MAINTENANCE_PATH,
]);

/** Props for {@link App}. */
export interface AppProps {
  /** The client every page reads through. */
  readonly api: WatchlampApi;
  /** The session every route but the account and public pages requires. */
  readonly auth: AuthClient<unknown>;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The Watchlamp dashboard: the frame and its routes behind sign-in,
 * the signed-out account pages, and the public privacy, terms and contact pages.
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
            path={VERIFY_EMAIL_PATH}
            element={
              <VerifyEmailPage source={api.source} apiBaseUrl={apiBaseUrl} />
            }
          />
          <Route
            path={RESET_PASSWORD_PATH}
            element={
              <ResetPasswordPage source={api.source} apiBaseUrl={apiBaseUrl} />
            }
          />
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
            <Route
              path={SIGN_UP_PATH}
              element={
                <SignUpPage source={api.source} apiBaseUrl={apiBaseUrl} />
              }
            />
            <Route
              path={FORGOT_PASSWORD_PATH}
              element={
                <ForgotPasswordPage
                  source={api.source}
                  apiBaseUrl={apiBaseUrl}
                />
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
              <Route path={NEW_MONITOR_PATH} element={<NewMonitorPage />} />
              <Route path={EDIT_MONITOR_PATH} element={<EditMonitorPage />} />
              <Route
                path="/monitors/:monitorId"
                element={<MonitorDetailPage />}
              />
              <Route
                path={MONITOR_CHECKS_PATH}
                element={<CheckHistoryPage />}
              />
              <Route path={ALERTS_PATH} element={<AlertChannelsPage />} />
              <Route
                path={`${ALERTS_PATH}/new/:type`}
                element={<NewChannelPage />}
              />
              <Route
                path={`${ALERTS_PATH}/:sinkId`}
                element={<ChannelPage />}
              />
              <Route
                path={STATUS_PAGES_PATH}
                element={<StatusPageListPage />}
              />
              <Route
                path={`${STATUS_PAGES_PATH}/:pageId`}
                element={<StatusPageDetailPage />}
              />
              <Route path={MAINTENANCE_PATH} element={<MaintenancePage />} />
              <Route
                path={NEW_MAINTENANCE_PATH}
                element={<NewMaintenancePage />}
              />
              <Route
                path={EDIT_MAINTENANCE_PATH}
                element={<EditMaintenancePage />}
              />
              {NAV_ITEMS.filter((item) => !BUILT_PATHS.has(item.path)).map(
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
