/**
 * The dashboard's theme store: a light, dark or system preference, persisted
 * per browser and painted as `data-theme` on `<html>` for `theme.css`.
 */

import {
  createThemeStore,
  type ThemeStoreOptions,
} from '@webbpulse/app-shell/theme';

/** How the dashboard's theme is stored and painted. */
export const THEME_OPTIONS = {
  storageKey: 'watchlamp.dashboard.theme',
  defaultPreference: 'system',
  modes: ['system', 'light', 'dark'],
  themeColor: { light: '#14203a', dark: '#0a0f1c' },
} as const satisfies ThemeStoreOptions;

/** The dashboard's one theme store, shared by every control that shows it. */
export const themeStore = createThemeStore(THEME_OPTIONS);
