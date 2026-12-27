import { Link } from 'react-router-dom';

import { EmptyMessage } from '../components/states';
import { PageHeader } from '../components/PageHeader';

/**
 * The page for a dashboard path that matches no route.
 *
 * @returns The page.
 */
export function NotFoundPage() {
  return (
    <section className="wl-page" data-testid="page-not-found">
      <PageHeader title="Page not found" />
      <EmptyMessage
        title="Nothing lives here"
        message="This address is not a dashboard page."
        action={<Link to="/monitors">Go to monitors</Link>}
      />
    </section>
  );
}
