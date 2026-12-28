import { useAuth } from '@webbpulse/auth/react';
import { ThemeToggle } from '@webbpulse/ui';
import { useId, useState } from 'react';
import { Link, NavLink, Outlet } from 'react-router-dom';

import type { DataSource } from '../config';
import { NAV_ITEMS } from '../navigation';
import { themeStore } from '../theme';
import { FixtureBanner } from './FixtureBanner';
import { ProductMark } from './ProductMark';

/** Props for {@link AppFrame}. */
export interface AppFrameProps {
  /** Where the pages' data comes from; fixture data is marked on every page. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
}

/**
 * The dashboard's frame: the header with the product mark, the primary
 * navigation, the theme toggle, sign-out and, in fixture mode, the fixture
 * marker, around the current page. When the tabs no longer fit, the navigation
 * folds into a menu button.
 *
 * @param props - The data source and the API origin.
 * @returns The frame with the routed page inside it.
 */
export function AppFrame({ source, apiBaseUrl }: AppFrameProps) {
  const { logout, isBusy } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const navId = useId();
  const isFixture = source === 'fixture';

  return (
    <div
      className="wl-app"
      data-testid="page-dashboard"
      data-api-base-url={apiBaseUrl}
      data-source={source}
    >
      <a className="wl-skip-link" href="#main">
        Skip to content
      </a>
      <header className="wl-header">
        <div className="wl-header-inner">
          <Link to="/" className="wl-brand" aria-label="Watchlamp home">
            <ProductMark />
            <span className="wl-wordmark" aria-hidden="true">
              watchlamp
            </span>
          </Link>
          <button
            type="button"
            className="wl-menu-button"
            aria-expanded={menuOpen}
            aria-controls={navId}
            onClick={() => {
              setMenuOpen((open) => !open);
            }}
          >
            <span className="wl-menu-icon" aria-hidden="true" />
            <span>Menu</span>
          </button>
          <nav
            id={navId}
            className="wl-nav"
            data-open={menuOpen}
            aria-label="Primary"
          >
            <ul className="wl-nav-list">
              {NAV_ITEMS.map((item) => (
                <li key={item.path}>
                  <NavLink
                    to={item.path}
                    className="wl-nav-link"
                    onClick={() => {
                      setMenuOpen(false);
                    }}
                  >
                    {item.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
          <div className="wl-header-tools">
            {isFixture ? (
              <span className="wl-fixture-badge" data-testid="fixture-badge">
                Fixture data
              </span>
            ) : null}
            <ThemeToggle store={themeStore} className="wl-theme-toggle" />
            <button
              type="button"
              className="wl-sign-out"
              disabled={isBusy}
              onClick={() => {
                void logout();
              }}
            >
              Sign out
            </button>
          </div>
        </div>
      </header>
      {isFixture ? <FixtureBanner /> : null}
      <main id="main" className="wl-main" tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}
