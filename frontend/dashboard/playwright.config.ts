import { defineConfig, devices } from '@playwright/test';
import { API_BASE_URL } from './e2e/build';

const BASE_URL = 'http://127.0.0.1:4173';

export default defineConfig({
  tsconfig: './tsconfig.e2e.json',
  testDir: './e2e',
  testMatch: '**/*.e2e.ts',
  fullyParallel: true,
  forbidOnly: true,
  retries: 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: BASE_URL,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `npm run build && npm run preview -- --host 127.0.0.1 --port 4173 --strictPort`,
    url: BASE_URL,
    env: { VITE_API_BASE_URL: API_BASE_URL, VITE_DATA_SOURCE: 'fixture' },
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
