import { EmptyMessage } from '../components/states';
import { PageHeader } from '../components/PageHeader';

/** Props for {@link ComingSoonPage}. */
export interface ComingSoonPageProps {
  /** The section's name, such as `Incidents`. */
  readonly title: string;
}

/**
 * The honest placeholder for a section the dashboard does not have yet.
 *
 * @param props - The section's name.
 * @returns The page.
 */
export function ComingSoonPage({ title }: ComingSoonPageProps) {
  return (
    <section className="wl-page" data-testid="page-coming-soon">
      <PageHeader title={title} />
      <EmptyMessage
        title="Coming soon"
        message={`The ${title.toLowerCase()} screen is not built yet.`}
      />
    </section>
  );
}
