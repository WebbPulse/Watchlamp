import { ConfigError, loadAppConfig, type ViteEnv } from '@webbpulse/config';

/** The build-time variables the dashboard reads from Vite. */
export interface DashboardEnv extends ViteEnv {
  readonly DEV: boolean;
  readonly VITE_API_BASE_URL?: string;
}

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
