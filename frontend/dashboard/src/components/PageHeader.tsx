import type { ReactNode } from 'react';

/** Props for {@link PageHeader}. */
export interface PageHeaderProps {
  /** The page's heading. */
  readonly title: ReactNode;
  /** A line under the heading. */
  readonly description?: ReactNode;
  /** Content above the heading, such as a back link. */
  readonly eyebrow?: ReactNode;
  /** Content at the heading's end, such as a count. */
  readonly aside?: ReactNode;
}

/**
 * The heading block every page starts with.
 *
 * @param props - The title, description, eyebrow and aside.
 * @returns The page header.
 */
export function PageHeader({
  title,
  description,
  eyebrow,
  aside,
}: PageHeaderProps) {
  return (
    <header className="wl-page-header">
      {eyebrow === undefined ? null : (
        <div className="wl-page-eyebrow">{eyebrow}</div>
      )}
      <div className="wl-page-title-row">
        <h1 className="wl-page-title">{title}</h1>
        {aside === undefined ? null : (
          <div className="wl-page-aside">{aside}</div>
        )}
      </div>
      {description === undefined ? null : (
        <p className="wl-page-description">{description}</p>
      )}
    </header>
  );
}
