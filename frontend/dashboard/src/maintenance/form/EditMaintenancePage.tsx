import { errorMessage } from '@webbpulse/api-client';
import { Button, ConfirmDialog } from '@webbpulse/ui';
import { useCallback, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { useWatchlampApi } from '../../api/context';
import { PageHeader } from '../../components/PageHeader';
import {
  EmptyMessage,
  ErrorState,
  LoadingState,
} from '../../components/states';
import { noticeState, useMaintenanceNotice } from '../notice';
import { MAINTENANCE_PATH } from '../paths';
import type { MaintenanceCreate, MaintenanceWindow } from '../schemas';
import { changeFrom, draftFrom } from './draft';
import { MaintenanceForm } from './MaintenanceForm';
import { describeSaveError, isMissing, type SaveProblem } from './problems';
import { useIsMounted } from './useIsMounted';
import { useLoaded } from './useLoaded';

/** Props for {@link CancelWindow}. */
interface CancelWindowProps {
  /** The window to cancel. */
  readonly window: MaintenanceWindow;
}

/**
 * The button that cancels a window, behind a confirm. A window that is
 * already gone counts as cancelled.
 *
 * @param props - The window.
 * @returns The button and its dialog.
 */
function CancelWindow({ window }: CancelWindowProps) {
  const api = useWatchlampApi();
  const navigate = useNavigate();
  const isMounted = useIsMounted();
  const [error, setError] = useState<string | null>(null);

  const cancel = async () => {
    setError(null);
    try {
      await api.maintenance.cancel(window.maintenance_id);
    } catch (reason) {
      if (!isMissing(reason)) {
        setError(
          errorMessage(reason, 'The maintenance window could not be cancelled.')
        );
        throw reason;
      }
    }
    if (isMounted()) {
      await navigate(MAINTENANCE_PATH, {
        replace: true,
        state: noticeState('cancelled'),
      });
    }
  };

  return (
    <ConfirmDialog
      trigger={
        <Button variant="destructive-outline" className="wl-maintenance-cancel">
          Cancel maintenance
        </Button>
      }
      title="Cancel this maintenance window?"
      variant="destructive"
      confirmLabel="Cancel maintenance"
      cancelLabel="Keep it"
      error={error}
      onOpenChange={() => {
        setError(null);
      }}
      onConfirm={cancel}
    >
      “{window.title}” will be deleted. This cannot be undone.
    </ConfirmDialog>
  );
}

/** Props for {@link EditWindow}. */
interface EditWindowProps {
  /** The window as the page first read it. */
  readonly initial: MaintenanceWindow;
}

/**
 * Edits one window against the version last read. A save based on a stale
 * version keeps the edits on screen until the user loads the latest.
 *
 * @param props - The window.
 * @returns The form and its outcome.
 */
function EditWindow({ initial }: EditWindowProps) {
  const api = useWatchlampApi();
  const arrival = useMaintenanceNotice();
  const [stored, setStored] = useState(initial);
  const [draft, setDraft] = useState(() => draftFrom(initial));
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<SaveProblem | null>(null);
  const [notice, setNotice] = useState<string | null>(
    arrival === 'scheduled' ? 'Maintenance scheduled.' : null
  );

  const replaceWith = async (
    read: () => Promise<MaintenanceWindow>,
    outcome: string
  ) => {
    setIsBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      const window = await read();
      setStored(window);
      setDraft(draftFrom(window));
      setNotice(outcome);
    } catch (error) {
      setProblem(describeSaveError(error));
    } finally {
      setIsBusy(false);
    }
  };

  const save = (body: MaintenanceCreate) => {
    const change = changeFrom(body, stored);
    if (change === null) {
      setProblem(null);
      setNotice('There are no changes to save.');
      return;
    }
    void replaceWith(
      () => api.maintenance.update(stored.maintenance_id, change),
      'Changes saved.'
    );
  };

  const loadLatest = () => {
    void replaceWith(
      () => api.maintenance.get(stored.maintenance_id),
      'Loaded the latest version.'
    );
  };

  return (
    <>
      <PageHeader
        eyebrow={<Link to={MAINTENANCE_PATH}>Maintenance</Link>}
        title="Edit maintenance"
        description={<span className="wl-break">{stored.title}</span>}
      />
      <div role="status">
        {notice === null ? null : <p className="wl-notice">{notice}</p>}
      </div>
      <MaintenanceForm
        draft={draft}
        onDraftChange={(next) => {
          setDraft(next);
          setNotice(null);
          setProblem((held) => (held?.isStale === true ? held : null));
        }}
        stored={stored}
        submitLabel="Save changes"
        isBusy={isBusy}
        problem={problem}
        problemAction={
          problem?.isStale === true ? (
            <Button variant="secondary" onClick={loadLatest}>
              Load latest
            </Button>
          ) : null
        }
        onSubmit={save}
      >
        <CancelWindow window={stored} />
      </MaintenanceForm>
    </>
  );
}

/** Props for {@link LoadedWindow}. */
interface LoadedWindowProps {
  /** The window's ID, from the route. */
  readonly maintenanceId: string;
}

/**
 * Reads one window and opens it for editing.
 *
 * @param props - The window's ID.
 * @returns The editor, or its loading, missing or error state.
 */
function LoadedWindow({ maintenanceId }: LoadedWindowProps) {
  const api = useWatchlampApi();
  const load = useCallback(
    (signal: AbortSignal) => api.maintenance.get(maintenanceId, { signal }),
    [api, maintenanceId]
  );
  const { data, error, retry } = useLoaded(load);

  if (data !== null) {
    return <EditWindow initial={data} />;
  }
  if (isMissing(error)) {
    return (
      <EmptyMessage
        title="Maintenance window not found"
        message="It may have been cancelled, or the link may be wrong."
        action={<Link to={MAINTENANCE_PATH}>Maintenance</Link>}
      />
    );
  }
  if (error !== null) {
    return (
      <ErrorState
        error={error}
        fallback="This maintenance window could not be loaded."
        onRetry={retry}
      />
    );
  }
  return <LoadingState label="Loading maintenance window" rows={4} />;
}

/**
 * The page that edits or cancels a maintenance window.
 *
 * @returns The page.
 */
export function EditMaintenancePage() {
  const { maintenanceId = '' } = useParams();
  return (
    <section className="wl-page" data-testid="page-maintenance-edit">
      <LoadedWindow key={maintenanceId} maintenanceId={maintenanceId} />
    </section>
  );
}
