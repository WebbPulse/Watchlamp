import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import { noticeState } from '../notice';
import { editMaintenancePath, MAINTENANCE_PATH } from '../paths';
import type { MaintenanceCreate } from '../schemas';
import { EMPTY_DRAFT } from './draft';
import { MaintenanceForm } from './MaintenanceForm';
import { describeSaveError, type SaveProblem } from './problems';
import { useIsMounted } from './useIsMounted';

/**
 * The page that schedules a maintenance window, then opens it for editing.
 *
 * @returns The page.
 */
export function NewMaintenancePage() {
  const api = useWatchlampApi();
  const navigate = useNavigate();
  const isMounted = useIsMounted();
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<SaveProblem | null>(null);

  const schedule = async (body: MaintenanceCreate) => {
    setIsBusy(true);
    setProblem(null);
    try {
      const window = await api.maintenance.schedule(body);
      if (isMounted()) {
        await navigate(editMaintenancePath(window.maintenance_id), {
          replace: true,
          state: noticeState('scheduled'),
        });
      }
    } catch (error) {
      setProblem(describeSaveError(error));
      setIsBusy(false);
    }
  };

  return (
    <section className="wl-page" data-testid="page-maintenance-new">
      <PageHeader
        eyebrow={<Link to={MAINTENANCE_PATH}>Maintenance</Link>}
        title="Schedule maintenance"
      />
      <MaintenanceForm
        draft={draft}
        onDraftChange={(next) => {
          setDraft(next);
          setProblem(null);
        }}
        stored={null}
        submitLabel="Schedule"
        isBusy={isBusy}
        problem={problem}
        onSubmit={(body) => void schedule(body)}
      />
    </section>
  );
}
