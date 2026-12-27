/// <reference types="vite/client" />
/// <reference types="@webbpulse/vitest-config/setup" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_DATA_SOURCE?: string;
}
