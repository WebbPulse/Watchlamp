import { Button } from '@webbpulse/ui';
import { Link } from 'react-router-dom';

import { PageHeader } from '../components/PageHeader';
import { MaintenanceList } from './list/MaintenanceList';
import './maintenance.css';
import { useMaintenanceNotice } from './notice';
import { NEW_MAINTENANCE_PATH } from './paths';

/**
 * The maintenance section's landing page: every window by phase, and the way
 * into scheduling another.
 *
 * @returns The page.
 */
export function MaintenancePage() {
  const notice = useMaintenanceNotice();
  return (
    <section className="wl-page" data-testid="page-maintenance">
      <PageHeader
        title="Maintenance"
        aside={
          <Button asChild>
            <Link to={NEW_MAINTENANCE_PATH}>Schedule maintenance</Link>
          </Button>
        }
      />
      {notice === 'cancelled' ? (
        <p className="wl-notice" role="status">
          Maintenance window cancelled.
        </p>
      ) : null}
      <MaintenanceList />
    </section>
  );
}
