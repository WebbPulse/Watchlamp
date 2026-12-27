import { LegalPage } from '@webbpulse/app-shell/legal';
import { ThemeToggle } from '@webbpulse/ui';
import { useEffect, type ReactNode } from 'react';

import { ProductMark } from '../components/ProductMark';
import { themeStore } from '../theme';
import { CONTACT_EMAIL, EFFECTIVE_DATE, EFFECTIVE_DATE_ISO } from './facts';
import { SiteFooter } from './SiteFooter';

/** Props for {@link PublicPage}. */
export interface PublicPageProps {
  /** The page heading, also shown in the document title. */
  readonly title: string;
  /** A line under the heading. */
  readonly summary: string;
  /** The word before the date; "Effective" when left out. */
  readonly dateLabel?: string;
  /** The page's sections. */
  readonly children: ReactNode;
}

/**
 * The frame of a page anyone can open without a session: the product mark, the
 * dated text and the site footer.
 *
 * @param props - The heading, summary and sections.
 * @returns The page.
 */
export function PublicPage({
  title,
  summary,
  dateLabel,
  children,
}: PublicPageProps) {
  useEffect(() => {
    const previous = document.title;
    document.title = `${title} | Watchlamp`;
    return () => {
      document.title = previous;
    };
  }, [title]);

  return (
    <LegalPage
      title={title}
      summary={summary}
      contactEmail={CONTACT_EMAIL}
      effectiveDate={EFFECTIVE_DATE}
      effectiveDateLabel={dateLabel ?? 'Effective'}
      effectiveDateTime={EFFECTIVE_DATE_ISO}
      classNames={{
        article: 'wl-legal',
        header: 'wl-legal-header',
        title: 'wl-page-title',
        summary: 'wl-page-description',
        effectiveDate: 'wl-legal-date',
        body: 'wl-legal-body',
      }}
      shell={publicShell}
    >
      {children}
    </LegalPage>
  );
}

/**
 * Wraps an article in the signed-out header and footer.
 *
 * @param article - The page's article.
 * @returns The whole page.
 */
function publicShell(article: ReactNode): ReactNode {
  return (
    <div className="wl-app" data-testid="page-public">
      <header className="wl-header">
        <div className="wl-header-inner">
          <a href="/" className="wl-brand" aria-label="Watchlamp home">
            <ProductMark />
            <span className="wl-wordmark">watchlamp</span>
          </a>
          <div className="wl-header-tools wl-header-tools-end">
            <ThemeToggle store={themeStore} className="wl-theme-toggle" />
          </div>
        </div>
      </header>
      <main className="wl-main">{article}</main>
      <SiteFooter />
    </div>
  );
}
