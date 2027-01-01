import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { HOME_PATH } from '../../auth/paths';
import { PageHeader } from '../../components/PageHeader';
import { useIsMounted } from '../../maintenance/form/useIsMounted';
import { cacheMonitor } from '../cache';
import { monitorPath } from '../paths';
import type { MonitorCreate } from '../schemas';
import { EMPTY_DRAFT } from './draft';
import { MonitorForm } from './MonitorForm';
import {
  describeSaveError,
  problemAfterEdit,
  type SaveProblem,
} from './problems';

/**
 * The page that creates a monitor and then opens it.
 *
 * @returns The page.
 */
export function NewMonitorPage() {
  const { monitorChanges, source } = useWatchlampApi();
  const navigate = useNavigate();
  const isMounted = useIsMounted();
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<SaveProblem | null>(null);

  const create = async (body: MonitorCreate) => {
    setIsBusy(true);
    setProblem(null);
    try {
      const monitor = await monitorChanges.create(body);
      cacheMonitor(source, monitor);
      if (isMounted()) {
        await navigate(monitorPath(monitor.monitor_id), { replace: true });
      }
    } catch (error) {
      setProblem(describeSaveError(error));
      setIsBusy(false);
    }
  };

  return (
    <section className="wl-page" data-testid="page-monitor-new">
      <PageHeader
        eyebrow={<Link to={HOME_PATH}>Monitors</Link>}
        title="New monitor"
      />
      <MonitorForm
        draft={draft}
        onDraftChange={(next) => {
          setDraft(next);
          setProblem((held) => problemAfterEdit(held, draft, next));
        }}
        stored={null}
        submitLabel="Create monitor"
        savingLabel="Creating"
        isSaving={isBusy}
        isBusy={isBusy}
        problem={problem}
        onSubmit={(body) => void create(body)}
      />
    </section>
  );
}
