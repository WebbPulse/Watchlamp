import { Navigate, Route, Routes } from 'react-router-dom';

import type { WatchlampApi } from './api/client';
import { WatchlampApiContext } from './api/context';
import { AppFrame } from './components/AppFrame';
import { MonitorDetailPage } from './monitors/MonitorDetailPage';
import { MonitorListPage } from './monitors/MonitorListPage';
import { NAV_ITEMS } from './navigation';
import { ComingSoonPage } from './pages/ComingSoonPage';
import { NotFoundPage } from './pages/NotFoundPage';

/** Props for {@link App}. */
export interface AppProps {
  /** The client every page reads through. */
  readonly api: WatchlampApi;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The Watchlamp dashboard: the frame and its routes. A router must be
 * provided above it.
 *
 * @param props - The client and the API origin.
 * @returns The routed application.
 */
export function App({ api, apiBaseUrl }: AppProps) {
  return (
    <WatchlampApiContext value={api}>
      <Routes>
        <Route
          element={<AppFrame source={api.source} apiBaseUrl={apiBaseUrl} />}
        >
          <Route index element={<Navigate to="/monitors" replace />} />
          <Route path="/monitors" element={<MonitorListPage />} />
          <Route path="/monitors/:monitorId" element={<MonitorDetailPage />} />
          {NAV_ITEMS.filter((item) => item.path !== '/monitors').map((item) => (
            <Route
              key={item.path}
              path={item.path}
              element={<ComingSoonPage title={item.label} />}
            />
          ))}
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </WatchlampApiContext>
  );
}
