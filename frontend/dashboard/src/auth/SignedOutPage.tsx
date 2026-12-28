import { ThemeToggle } from '@webbpulse/ui';
import type { ReactNode } from 'react';

import { FixtureBanner } from '../components/FixtureBanner';
import { ProductMark } from '../components/ProductMark';
import { StreetScene } from '../components/StreetScene';
import type { DataSource } from '../config';
import { SiteFooter } from '../legal/SiteFooter';
import { themeStore } from '../theme';

/** Props for {@link SignedOutPage}. */
export interface SignedOutPageProps {
  /** Where this build's data comes from; fixture data is marked. */
  readonly source: DataSource;
  /** The API origin this build talks to. */
  readonly apiBaseUrl: string;
  /** The `data-testid` of the page's main region. */
  readonly testId: string;
  /** The page's heading. */
  readonly title: string;
  /** What the card holds below the heading. */
  readonly children: ReactNode;
}

/**
 * The frame every signed-out account page shares: the header, one card beside
 * the night street, and the footer.
 *
 * @param props - The page's identity, heading and content.
 * @returns The page.
 */
export function SignedOutPage({
  source,
  apiBaseUrl,
  testId,
  title,
  children,
}: SignedOutPageProps) {
  return (
    <div
      className="wl-app"
      data-testid="page-dashboard"
      data-api-base-url={apiBaseUrl}
      data-source={source}
    >
      <header className="wl-header">
        <div className="wl-header-inner">
          <span className="wl-brand">
            <ProductMark />
            <span className="wl-wordmark">watchlamp</span>
          </span>
          <div className="wl-header-tools wl-header-tools-end">
            <ThemeToggle store={themeStore} className="wl-theme-toggle" />
          </div>
        </div>
      </header>
      {source === 'fixture' ? <FixtureBanner /> : null}
      <main className="wl-main wl-sign-in" data-testid={testId}>
        <section className="wl-card wl-sign-in-card">
          <h1 className="wl-page-title">{title}</h1>
          {children}
        </section>
        <div className="wl-night">
          <StreetScene />
          <p className="wl-night-line">The night shift for your endpoints.</p>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
