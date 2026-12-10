/** The build-time variables the dashboard reads from Vite. */
export interface DashboardEnv {
  readonly DEV: boolean;
  readonly VITE_API_BASE_URL?: string;
}

/** The API origin a local dev server talks to when none is configured. */
export const DEV_API_BASE_URL = 'http://127.0.0.1:8000';

/**
 * Resolve the API base URL this build was made for.
 *
 * A production build must be given `VITE_API_BASE_URL`; the dev server falls
 * back to the local backend.
 *
 * @param env - The Vite environment, normally `import.meta.env`.
 * @returns The absolute http or https origin, without a trailing slash.
 * @throws Error when the value is missing outside dev, or is not an absolute http or https URL.
 */
export function readApiBaseUrl(env: DashboardEnv): string {
  const configured = env.VITE_API_BASE_URL?.trim() ?? '';
  const raw = configured === '' && env.DEV ? DEV_API_BASE_URL : configured;
  if (raw === '') {
    throw new Error(
      'VITE_API_BASE_URL is not set, so this build does not know its API.'
    );
  }
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new Error(`VITE_API_BASE_URL is not an absolute URL: ${raw}`);
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    throw new Error(`VITE_API_BASE_URL must be http or https, got ${raw}`);
  }
  return raw.replace(/\/+$/, '');
}
