import { Button } from '@webbpulse/ui';
import { useCallback, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import type { Monitor } from '../../api/schemas';
import { HOME_PATH } from '../../auth/paths';
import { PageHeader } from '../../components/PageHeader';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { useIsMounted } from '../../maintenance/form/useIsMounted';
import { useLoaded } from '../../maintenance/form/useLoaded';
import { DeleteMonitor } from '../actions/DeleteMonitor';
import { cacheMonitor } from '../cache';
import { monitorPath } from '../paths';
import type { MonitorCreate } from '../schemas';
import { changeFrom, draftFrom } from './draft';
import { MonitorForm } from './MonitorForm';
import {
  describeSaveError,
  isMissing,
  problemAfterEdit,
  type SaveProblem,
} from './problems';

/** Props for {@link EditMonitor}. */
interface EditMonitorProps {
  /** The monitor as the page first read it. */
  readonly initial: Monitor;
}

/**
 * Edits one monitor against the version last read. A save based on a stale
 * version keeps the edits on screen until the user reloads.
 *
 * @param props - The monitor.
 * @returns The form and its outcome.
 */
function EditMonitor({ initial }: EditMonitorProps) {
  const api = useWatchlampApi();
  const navigate = useNavigate();
  const isMounted = useIsMounted();
  const [stored, setStored] = useState(initial);
  const [draft, setDraft] = useState(() => draftFrom(initial));
  const [request, setRequest] = useState<'save' | 'reload' | null>(null);
  const [problem, setProblem] = useState<SaveProblem | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const replaceWith = async (
    kind: 'save' | 'reload',
    read: () => Promise<Monitor>,
    outcome: string
  ) => {
    setRequest(kind);
    setProblem(null);
    setNotice(null);
    try {
      const monitor = await read();
      cacheMonitor(api.source, monitor);
      setStored(monitor);
      setDraft(draftFrom(monitor));
      setNotice(outcome);
    } catch (error) {
      setProblem(describeSaveError(error));
    } finally {
      setRequest(null);
    }
  };

  const save = (body: MonitorCreate) => {
    const change = changeFrom(body, stored);
    if (change === null) {
      setProblem(null);
      setNotice('There are no changes to save.');
      return;
    }
    void replaceWith(
      'save',
      () => api.monitorChanges.update(stored.monitor_id, change),
      'Changes saved.'
    );
  };

  const reload = () => {
    void replaceWith(
      'reload',
      () => api.getMonitor(stored.monitor_id),
      'Loaded the latest version.'
    );
  };

  return (
    <>
      <PageHeader
        eyebrow={
          <Link className="wl-break" to={monitorPath(stored.monitor_id)}>
            {stored.name}
          </Link>
        }
        title="Edit monitor"
      />
      <div role="status">
        {notice === null ? null : <p className="wl-notice">{notice}</p>}
      </div>
      <MonitorForm
        draft={draft}
        onDraftChange={(next) => {
          setDraft(next);
          setNotice(null);
          setProblem((held) => problemAfterEdit(held, draft, next));
        }}
        stored={stored}
        submitLabel="Save changes"
        savingLabel="Saving"
        isSaving={request === 'save'}
        isBusy={request !== null}
        problem={problem}
        problemAction={
          problem?.isStale === true ? (
            <Button variant="secondary" onClick={reload}>
              Reload
            </Button>
          ) : null
        }
        onSubmit={save}
      >
        <DeleteMonitor
          monitor={stored}
          trigger={
            <Button
              variant="destructive-outline"
              className="wl-monitor-form-delete"
            >
              Delete monitor
            </Button>
          }
          onDeleted={async () => {
            if (isMounted()) {
              await navigate(HOME_PATH, { replace: true });
            }
          }}
        />
      </MonitorForm>
    </>
  );
}

/** Props for {@link LoadedMonitor}. */
interface LoadedMonitorProps {
  /** The monitor's ID, from the route. */
  readonly monitorId: string;
}

/**
 * Reads one monitor and opens it for editing.
 *
 * @param props - The monitor's ID.
 * @returns The editor, or its loading, missing or error state.
 */
function LoadedMonitor({ monitorId }: LoadedMonitorProps) {
  const api = useWatchlampApi();
  const load = useCallback(
    (signal: AbortSignal) => api.getMonitor(monitorId, { signal }),
    [api, monitorId]
  );
  const { data, error, retry } = useLoaded(load);

  if (data !== null) {
    return <EditMonitor initial={data} />;
  }
  if (isMissing(error)) {
    return (
      <EmptyMessage
        title="Monitor not found"
        message="It may have been deleted, or the link may be wrong."
        action={<Link to={HOME_PATH}>Monitors</Link>}
      />
    );
  }
  if (error !== null) {
    return (
      <ErrorState
        error={error}
        fallback="This monitor could not be loaded."
        onRetry={retry}
      />
    );
  }
  return <LoadingState label="Loading monitor" rows={6} />;
}

/**
 * The page that edits or deletes a monitor.
 *
 * @returns The page.
 */
export function EditMonitorPage() {
  const { monitorId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-monitor-edit">
      <LoadedMonitor key={monitorId} monitorId={monitorId} />
    </section>
  );
}
