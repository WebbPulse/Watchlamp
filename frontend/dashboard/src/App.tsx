import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type { AuthClient, AuthSessionEndedError } from '@webbpulse/auth';
import { AuthProvider } from '@webbpulse/auth/react';
import { RequireAuth, RequireGuest } from '@webbpulse/auth/react-router';
import { Navigate, Route, Routes } from 'react-router-dom';

import { ChannelPage } from './alerts/channel/ChannelPage';
import { NewChannelPage } from './alerts/channel/NewChannelPage';
import { ALERTS_PATH } from './alerts/channels';
import { AlertChannelsPage } from './alerts/list/AlertChannelsPage';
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
  /** The session every route but sign-in and the public pages requires. */
  readonly auth: AuthClient<unknown>;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
  /** Loads the page again. Defaults to reloading the browser's page. */
  readonly reloadPage?: () => void;
}

/** Loads the browser's page again. */
function reloadBrowserPage(): void {
  window.location.reload();
}

/**
 * The Watchlamp dashboard: the frame and its routes behind sign-in,
 * and the public privacy, terms and contact pages.
 * A router must be provided above it. What one session read is dropped from
 * the shared cache when it ends, so the next one never sees it. When the
 * browser's session moved to another account, the page also loads again, which
 * drops everything else held in memory and starts as that account.
 *
 * @param props - The clients, the API origin and how to load the page again.
 * @returns The routed application.
 */
export function App({
  api,
  auth,
  apiBaseUrl,
  reloadPage = reloadBrowserPage,
}: AppProps) {
  /**
   * Drops what the ended session had read, and loads the page again when the
   * session ended because the account changed.
   *
   * @param ending - Why the session ended.
   */
  const handleSessionEnded = (ending: AuthSessionEndedError) => {
    clearPolledQueryCache();
    if (ending.reason === 'account-changed') {
      reloadPage();
    }
  };

  return (
    <AuthProvider client={auth} onSessionEnded={handleSessionEnded}>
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
