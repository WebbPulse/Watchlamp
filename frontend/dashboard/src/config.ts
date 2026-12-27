import { ConfigError, loadAppConfig, type ViteEnv } from '@webbpulse/config';

/** The build-time variables the dashboard reads from Vite. */
export interface DashboardEnv extends ViteEnv {
  readonly DEV: boolean;
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_DATA_SOURCE?: string;
}

/**
 * Where the dashboard's data comes from: the Watchlamp API, or the built-in
 * fixtures used for local development and end to end tests.
 */
export type DataSource = 'live' | 'fixture';

/** The API origin a local dev server talks to when none is configured. */
export const DEV_API_BASE_URL = 'http://127.0.0.1:8000';

/**
 * Resolve the API base URL this build was made for, through the shared
 * `@webbpulse/config` loader.
 *
 * A production build must be given `VITE_API_BASE_URL`; the dev server falls
 * back to the local backend. The API lives on its own origin, so a root
 * relative path is refused.
 *
 * @param env - The Vite environment, normally `import.meta.env`.
 * @returns The absolute http or https origin, without a trailing slash.
 * @throws {ConfigError} When the value is missing outside dev, is not an absolute http or https URL, or is a root relative path.
 */
export function readApiBaseUrl(env: DashboardEnv): string {
  const { apiBaseUrl } = loadAppConfig(
    env,
    env.DEV ? { defaultApiBaseUrl: DEV_API_BASE_URL } : {}
  );
  if (apiBaseUrl.startsWith('/')) {
    throw new ConfigError([
      `VITE_API_BASE_URL must be an absolute URL, got "${apiBaseUrl}"`,
    ]);
  }
  return apiBaseUrl;
}

/**
 * Resolve where this build reads its data from.
 *
 * Only an explicit `VITE_DATA_SOURCE=fixture` turns on fixture data; an unset
 * or empty value, or `live`, reads the Watchlamp API. Deployed builds never set
 * it.
 *
 * @param env - The Vite environment, normally `import.meta.env`.
 * @returns The data source.
 * @throws {ConfigError} When the value is anything other than `live` or `fixture`.
 */
export function readDataSource(env: DashboardEnv): DataSource {
  const value = env.VITE_DATA_SOURCE?.trim() ?? '';
  if (value === '' || value === 'live') {
    return 'live';
  }
  if (value === 'fixture') {
    return 'fixture';
  }
  throw new ConfigError([
    `VITE_DATA_SOURCE must be "live" or "fixture", got "${value}"`,
  ]);
}
