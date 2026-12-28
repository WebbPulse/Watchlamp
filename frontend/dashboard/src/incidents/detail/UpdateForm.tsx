import { Button, Field, Select, Textarea } from '@webbpulse/ui';
import { useRef, useState, type FormEvent } from 'react';

import { useWatchlampApi } from '../../api/context';
import '../../maintenance/maintenance.css';
import { STATUS_LABELS } from '../display';
import { incidentUpdateCreateSchema, type Incident } from '../schemas';
import './detail.css';
import {
  describePostError,
  draftFor,
  MAX_UPDATE_LENGTH,
  rebase,
  type PostProblem,
  type UpdateDraft,
} from './updateDraft';
import { publishIncident } from './useIncident';

/** Every status an update may set, in the order an incident moves through them. */
const STATUSES = incidentUpdateCreateSchema.shape.status;

/** The choices of the status select. */
const STATUS_OPTIONS = STATUSES.options.map((status) => ({
  value: status,
  label: STATUS_LABELS[status],
}));

/** Props for {@link UpdateForm}. */
export interface UpdateFormProps {
  /** The incident as last read. */
  readonly incident: Incident;
}

/**
 * Posts updates on an incident until it is resolved. An update is held to the
 * version it was started against, so a change made meanwhile is refused and
 * the text stays until the latest version is loaded.
 *
 * @param props - The incident.
 * @returns The form, or a line saying the incident takes no more updates.
 */
export function UpdateForm({ incident }: UpdateFormProps) {
  const api = useWatchlampApi();
  const textarea = useRef<HTMLTextAreaElement>(null);
  const [started, setStarted] = useState<UpdateDraft | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [isRefused, setIsRefused] = useState(false);
  const [problem, setProblem] = useState<PostProblem | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const draft = started ?? draftFor(incident);
  const isClosed = incident.status === 'resolved';
  const isEmpty = draft.body.trim() === '';

  const edit = (change: Partial<UpdateDraft>) => {
    setStarted({ ...draft, ...change });
    setNotice(null);
    setProblem((held) => (held?.isStale === true ? held : null));
  };

  const run = async (work: () => Promise<void>) => {
    setIsBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      await work();
    } catch (error) {
      setProblem(describePostError(error));
    } finally {
      setIsBusy(false);
    }
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isBusy || isClosed) {
      return;
    }
    setIsRefused(isEmpty);
    if (isEmpty) {
      textarea.current?.focus();
      return;
    }
    void run(async () => {
      const posted = await api.incidents.postUpdate(incident.incident_id, {
        status: draft.status,
        body: draft.body.trim(),
        version: draft.version,
      });
      publishIncident(api.source, posted.incident);
      setStarted(null);
      setNotice(
        posted.status === 'resolved' ? 'Incident resolved.' : 'Update posted.'
      );
    });
  };

  const loadLatest = () => {
    void run(async () => {
      const latest = await api.incidents.get(incident.incident_id);
      publishIncident(api.source, latest);
      setStarted(rebase(draft, latest));
      setNotice('Loaded the latest version.');
    });
  };

  return (
    <section
      className="wl-card wl-detail-card"
      aria-labelledby="incident-update"
    >
      <div className="wl-update-head">
        <h2 id="incident-update" className="wl-section-title">
          Post an update
        </h2>
        {isClosed ? null : (
          <Button
            variant="secondary"
            disabled={isBusy}
            onClick={() => {
              edit({ status: 'resolved', isStatusChosen: true });
              textarea.current?.focus();
            }}
          >
            Resolve
          </Button>
        )}
      </div>
      <div role="status">
        {notice === null ? null : <p className="wl-notice">{notice}</p>}
      </div>
      {isClosed ? (
        <p className="wl-update-note">
          This incident is resolved, so it takes no more updates.
        </p>
      ) : null}
      {isClosed && started === null ? null : (
        <form onSubmit={submit} noValidate>
          <fieldset className="wl-update-fields" disabled={isBusy}>
            {problem === null || isClosed ? null : (
              <div className="wl-problem" role="alert">
                <p>{problem.message}</p>
                {problem.isStale ? (
                  <Button variant="secondary" onClick={loadLatest}>
                    Load latest
                  </Button>
                ) : null}
              </div>
            )}
            <Field label="Status">
              {(control) => (
                <Select
                  {...control}
                  options={STATUS_OPTIONS}
                  value={draft.status}
                  disabled={isBusy || isClosed}
                  onValueChange={(value) => {
                    edit({
                      status: STATUSES.parse(value),
                      isStatusChosen: true,
                    });
                  }}
                />
              )}
            </Field>
            <Field
              label="Update"
              required
              hint="You can use Markdown."
              error={isRefused && isEmpty ? 'Write an update.' : undefined}
            >
              {(control) => (
                <Textarea
                  {...control}
                  ref={textarea}
                  name="body"
                  rows={5}
                  maxLength={MAX_UPDATE_LENGTH}
                  readOnly={isClosed}
                  value={draft.body}
                  onChange={(event) => {
                    edit({ body: event.target.value });
                  }}
                />
              )}
            </Field>
            {isClosed ? null : (
              <div className="wl-update-actions">
                <Button type="submit" loading={isBusy}>
                  {draft.status === 'resolved'
                    ? 'Post and resolve'
                    : 'Post update'}
                </Button>
                <p className="wl-update-note">
                  Updates are public. They appear on every status page that
                  shows this incident.
                </p>
              </div>
            )}
          </fieldset>
        </form>
      )}
    </section>
  );
}
